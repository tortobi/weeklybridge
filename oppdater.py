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

# Missklikk: nettklubb med turneringer nesten hver dag
MISSKLIKK_KLUBB = "0208"
MISSKLIKK_LISTE = "https://missklikk.no/Resultater"
MISSKLIKK_DAGER = 7              # bare turneringer fra siste uke
SVAK_MP = 150                   # lokale spillere under dette vises også på 2.–3. plass
KRETS_ID = "10"                  # NBF Aust-Agder på bridge.no (mesterpoengoversikt)

# Ukens handikapforbedring. Handikap oppdateres ca. 40 timer etter turneringen,
# så uka som telles slutter HCP_FORSINKELSE dager før kjøringen.
HCP_FORSINKELSE = 2
HCP_DAGER = 7
UFLAKS_MIN_MP = 150              # "Ukens uflaks" (størst økning i handikap) bare for erfarne spillere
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
    topp: list[Par] = field(default_factory=list)       # scratch (eller eneste liste)
    hcp_topp: list[Par] = field(default_factory=list)   # med handikap, bare i HCP-turneringer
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
        # Hver celle er (tekst, data-switch). I HCP-turneringer ligger scratch-verdiene
        # i attributtet data-switch, som knappen "Scratch | HCP" bytter inn på siden.
        self.tabeller: list[list[list[tuple[str, str]]]] = []
        self._stack: list[list[list[tuple[str, str]]]] = []
        self._celle: list[str] | None = None
        self._switch = ""
        self.h1 = ""
        self._i_h1 = False
        self.tekst: list[str] = []
        self.har_scratch_knapp = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a" and "scratch-button" in (a.get("class") or ""):
            self.har_scratch_knapp = True
        if tag == "table":
            self._stack.append([])
        elif tag == "tr" and self._stack:
            self._stack[-1].append([])
        elif tag in ("td", "th") and self._stack:
            self._celle = []
            self._switch = (a.get("data-switch") or "").strip()
        elif tag == "h1":
            self._i_h1 = True

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._celle is not None and self._stack:
            if not self._stack[-1]:
                self._stack[-1].append([])
            self._stack[-1][-1].append((" ".join("".join(self._celle).split()), self._switch))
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


def norsk_tall(verdi: str) -> str:
    """'60.32' -> '60,32'"""
    try:
        return f"{float(verdi):.2f}".replace(".", ",")
    except ValueError:
        return verdi


def lag_score(pst: str, poeng: str) -> str:
    return f"{pst} %" if pst else (f"{poeng} poeng" if poeng else "")


def les_klubbresultat(klubbnr: str, nokkel: str) -> tuple[str, str, list[Par], list[Par]]:
    """Returnerer (tittel, antall, topp, hcp_topp). For HCP-turneringer er topp scratch-listen."""
    side = hent(resultat_url(klubbnr, nokkel))
    if not side:
        raise RuntimeError("fant ikke resultatsiden")
    return tolk_resultat(side)


def resultat_url(klubbnr: str, nokkel: str) -> str:
    return f"{BASE}/layout/set/fullscreen/result/view/{klubbnr}/{nokkel}?external=true&hide_back=true"


def tolk_resultat(side: str) -> tuple[str, str, list[Par], list[Par]]:
    p = TabellParser()
    p.feed(side)
    fulltekst = " ".join(p.tekst)
    m = re.search(r"par:\s*(\d+)", fulltekst)
    antall = f"{m.group(1)} par" if m else ""
    if not m:
        m = re.search(r"lag:\s*(\d+)", fulltekst)
        antall = f"{m.group(1)} lag" if m else ""

    for tabell in p.tabeller:
        if not tabell or "Plass" not in [c[0] for c in tabell[0]]:
            continue
        hode = [c[0] for c in tabell[0]]
        idx = {k: hode.index(k) for k in hode if k}
        i_navn = idx.get("Navn", idx.get("Lag", 2))
        i_klubb = idx.get("Klubb")
        i_pst = idx.get("%")
        i_poeng = idx.get("Poeng", idx.get("Sum"))
        rader = [r for r in tabell[1:] if len(r) >= len(hode) and r[0][0]]  # hopp over detaljrader

        def celle(rad, i, scratch=False):
            if i is None:
                return ""
            tekst, switch = rad[i]
            return norsk_tall(switch) if scratch else tekst.strip()

        def par_fra(rad, scratch=False) -> Par:
            return Par(
                plass=(rad[0][1] if scratch else rad[0][0]).strip(),
                navn=rad[i_navn][0],
                klubb=rad[i_klubb][0] if i_klubb is not None else "",
                score=lag_score(celle(rad, i_pst, scratch), celle(rad, i_poeng, scratch)),
            )

        er_hcp = p.har_scratch_knapp and all(r[0][1] for r in rader)
        if not er_hcp:
            return p.h1.strip(), antall, [par_fra(r) for r in rader[:ANTALL_TOPP]], []

        def sortering(r):
            try:
                pst = -float(r[i_pst][1]) if i_pst is not None else 0.0
            except ValueError:
                pst = 0.0
            try:
                return (int(r[0][1]), pst)
            except ValueError:
                return (10**6, pst)

        scratch = [par_fra(r, scratch=True) for r in sorted(rader, key=sortering)[:ANTALL_TOPP]]
        hcp = [par_fra(r) for r in rader[:ANTALL_TOPP]]
        return p.h1.strip(), antall, scratch, hcp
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
    for p in t.topp + t.hcp_topp:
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


# ---------------------------------------------------------------- Missklikk
@dataclass
class Medlem:
    navn: str
    klubb: str        # hovedklubb
    mp: float
    profil: str = ""  # spillerprofil på bridge.no


@dataclass
class HcpForbedring:
    medlem: Medlem
    fra: float
    til: float
    turneringer: int
    start: dt.date
    slutt: dt.date

    @property
    def forbedring(self) -> float:
        return round(self.fra - self.til, 1)


@dataclass
class Lokal:
    navn: str
    klubb: str
    mp: float | None


@dataclass
class MkPlass:
    dato: dt.date
    turnering: str
    url: str
    antall: str
    navn: str                                   # paret
    plasser: list[tuple[str, Par]]              # ("Scratch"/"Med handikap", plassering)
    lokale: list[Lokal]


def hent_kretsmedlemmer() -> dict[str, Medlem]:
    """Medlemsnummer -> medlem (med mesterpoeng) for alle i kretsen, fra bridge.no."""
    medlemmer: dict[str, Medlem] = {}
    for offset in range(0, 4000, 40):
        url = (f"{BASE}/bridgemodule/medlemmer_json?kretsid={KRETS_ID}"
               f"&node_url_alias=Organisasjon%2FKretser-klubber&offset={offset}&sortMethod=name")
        tekst = json.loads(hent(url) or "{}").get("html", "")
        nye = 0
        for rad in tekst.split("<tr")[1:]:
            mnr = re.search(r'rel="(\d+)">\d+</a>', rad)
            mp = re.search(r'/\(show\)/mp"[^>]*>([^<]+)</a>', rad)
            if not (mnr and mp) or mnr.group(1) in medlemmer:
                continue
            navn = re.search(r'</td>\s*<td align="left">([^<]+)</td>', rad)
            klubb = re.search(r'club\.gif"[^>]*title="([^"]+)"', rad)
            etter, _, fornavn = html.unescape(navn.group(1)).partition(", ") if navn else ("", "", "")
            try:
                poeng = float(re.sub(r"[^\d,]", "", mp.group(1)).replace(",", "."))
            except ValueError:
                continue
            profil = re.search(r'<a href="([^"]+)" class="nyroModal" rel="\d+">\d+</a>', rad)
            medlemmer[mnr.group(1)] = Medlem(f"{fornavn} {etter}".strip(),
                                             html.unescape(klubb.group(1)) if klubb else "", poeng,
                                             html.unescape(profil.group(1)) if profil else "")
            nye += 1
        if not nye:
            break
    return medlemmer


def hcp_endring(m: Medlem, start: dt.date, slutt: dt.date) -> HcpForbedring | None:
    """Handikap før første og etter siste turnering i perioden, fra spillerprofilen."""
    if not m.profil:
        return None
    side = hent(m.profil.rstrip("/") + "/(show)/hcp")
    if not side:
        return None
    p = TabellParser()
    p.feed(side)
    for tabell in p.tabeller:
        hode = [c[0] for c in tabell[0]] if tabell else []
        if not {"Dato", "Nytt", "Gammel"} <= set(hode):
            continue
        i_dato, i_ny, i_gml = hode.index("Dato"), hode.index("Nytt"), hode.index("Gammel")
        rader = []   # nyeste først, slik tabellen er sortert
        for r in tabell[1:]:
            try:
                d = dt.date.fromisoformat(r[i_dato][0])
                if start <= d <= slutt:
                    rader.append((float(r[i_ny][0]), float(r[i_gml][0])))
            except (ValueError, IndexError):
                continue
        if not rader:
            return None
        return HcpForbedring(m, fra=rader[-1][1], til=rader[0][0], turneringer=len(rader),
                             start=start, slutt=slutt)
    return None


def ukens_hcp_endringer(medlemmer: dict[str, Medlem], idag: dt.date
                        ) -> tuple[HcpForbedring | None, HcpForbedring | None]:
    """(største forbedring, største økning blant spillere med minst UFLAKS_MIN_MP)."""
    slutt = idag - dt.timedelta(days=HCP_FORSINKELSE)
    start = slutt - dt.timedelta(days=HCP_DAGER - 1)
    with ThreadPoolExecutor(max_workers=6) as pool:
        alle = [x for x in pool.map(lambda m: safe_stille(hcp_endring, m, start, slutt), medlemmer.values()) if x]
    bedre = [x for x in alle if x.forbedring > 0]
    verre = [x for x in alle if x.forbedring < 0 and x.medlem.mp >= UFLAKS_MIN_MP]
    return (max(bedre, key=lambda x: (x.forbedring, -x.til)) if bedre else None,
            min(verre, key=lambda x: (x.forbedring, x.til)) if verre else None)


def safe_stille(fn, *args):
    try:
        return fn(*args)
    except Exception:  # noqa: BLE001
        return None


def missklikk_turneringer(idag: dt.date) -> list[tuple[str, dt.date, str]]:
    """(nøkkel, dato, lenke) for Missklikk-turneringene siste uke."""
    side = hent(MISSKLIKK_LISTE) or ""
    funnet = re.findall(
        rf'<a href="(/result/view/{MISSKLIKK_KLUBB}/([^"?]+)\?node=\d+)"\s*>[^<]*</a>\s*</td>\s*'
        r'<td>\s*<a[^>]*>(\d{4}-\d\d-\d\d)</a>', side)
    ut, sett = [], set()
    for sti, nokkel, d in funnet:
        dato = dt.date.fromisoformat(d)
        if 0 <= (idag - dato).days <= MISSKLIKK_DAGER and nokkel not in sett:
            sett.add(nokkel)
            ut.append((nokkel, dato, "https://missklikk.no" + sti))
    return ut


def ruter_mnr(tekst: str, navn: str) -> list[str]:
    """Medlemsnumrene til paret, fra Ruter-filen (to tall etter navnet)."""
    for linje in tekst.splitlines():
        i = linje.find(navn)
        if i >= 0:
            m = re.search(r"(?<![\d,])(\d+)\s+(\d+)(?=\s{2,}|\s*$)", linje[i + len(navn):])
            return [m.group(1), m.group(2)] if m else []
    return []


def missklikk_plasser(idag: dt.date, medlemmer: dict[str, Medlem],
                      klubbnavn: list[str]) -> list[MkPlass]:
    """Lokale par blant topp 3: vinnere alltid, 2.–3. plass når de lokale har under SVAK_MP."""
    krets_klubber = {k.lower() for k in klubbnavn}
    samlet: dict[tuple, MkPlass] = {}   # én oppføring per par og turnering (scratch og HCP samlet)
    for nokkel, dato, lenke in missklikk_turneringer(idag):
        side = hent(resultat_url(MISSKLIKK_KLUBB, nokkel))
        if not side:
            continue
        tittel, antall, topp, hcp_topp = tolk_resultat(side)
        rm = re.search(rf"(/var/ruter/html/{MISSKLIKK_KLUBB}/[^\s>\"']+\.htm)", side)
        ruter = html.unescape(re.sub(r"<[^>]+>", "", hent(BASE + rm.group(1), encoding="cp1252") or "")) if rm else ""
        if hcp_topp:
            lister = [("Scratch", topp), ("Med handikap", hcp_topp)]
        else:
            lister = [("Med handikap" if "hcp" in nokkel.lower() else "Scratch", topp)]
        grunnavn = re.sub(r"\s*hcp\s*$", "", tittel, flags=re.I).strip()
        for liste, pars in lister:
            for p in pars:
                try:
                    plass = int(p.plass)
                except ValueError:
                    continue
                spillere = [s.strip() for s in p.navn.split(" - ")]
                mnr = ruter_mnr(ruter, p.navn)
                klubber = [s.strip() for s in p.klubb.split(" - ")]
                lokale = []
                for i, navn in enumerate(spillere):
                    m = medlemmer.get(mnr[i]) if i < len(mnr) else None
                    egne = klubber[i].split("|") if i < len(klubber) else []
                    lokal_klubb = next((k.strip() for k in egne if k.strip().lower() in krets_klubber), "")
                    if m or lokal_klubb:
                        lokale.append(Lokal(navn, lokal_klubb or (m.klubb if m else ""), m.mp if m else None))
                if not lokale:
                    continue
                svake = all(l.mp is not None and l.mp < SVAK_MP for l in lokale)
                if plass != 1 and not svake:
                    continue
                k = (dato, grunnavn.lower(), par_nokkel(p.navn))
                if k not in samlet:
                    samlet[k] = MkPlass(dato, grunnavn, lenke, antall, p.navn, [], lokale)
                post = samlet[k]
                if liste not in [l for l, _ in post.plasser]:
                    post.plasser.append((liste, p))
                    if liste == "Scratch":
                        post.url = lenke   # scratch-siden er mest naturlig å lenke til
    ut = list(samlet.values())
    for x in ut:
        x.plasser.sort(key=lambda lp: lp[0] != "Scratch")
    ut.sort(key=lambda x: (-x.dato.toordinal(), min(int(p.plass) for _, p in x.plasser), x.turnering))
    return ut


# ---------------------------------------------------------------- formattering
def dato_lang(d: dt.date) -> str:
    return f"{UKEDAGER[d.weekday()]} {d.day}. {MANEDER[d.month - 1]}"


def oppdatert_tekst(t: dt.datetime) -> str:
    return f"{UKEDAGER[t.weekday()]} {t.day}. {MANEDER[t.month - 1]} kl. {t:%H.%M}"


def prosent_verdi(score: str) -> float | None:
    if not score.endswith("%"):
        return None
    try:
        return float(score.rstrip(" %").replace(",", "."))
    except ValueError:
        return None


def del_score(score: str) -> tuple[str, str]:
    """'75,00 %' -> ('75,00', '%'), '49,00 poeng' -> ('49,00', 'poeng')."""
    tall, _, enhet = score.partition(" ")
    return tall, enhet


def penere_navn(navn: str) -> str:
    return navn.replace(" - ", " og ")


e = html.escape


def lag_par(p: Par, vinner: bool, vis_sim: bool = True) -> str:
    tall, enhet = del_score(p.score)
    sim = f'<span class="simplass">{e(p.sim_plass)} i simultanen</span>' if p.sim_plass and vis_sim else ""
    klasse = "par vinner" if vinner else "par"
    return (
        f'<li class="{klasse}">'
        f'<span class="plass" aria-label="Plass {e(p.plass)}">{e(p.plass)}</span>'
        f'<span class="navn">{e(penere_navn(p.navn))}{sim}</span>'
        f'<span class="score"><span class="tall">{e(tall)}</span>'
        f'<span class="enhet">{e(enhet)}</span></span>'
        f"</li>"
    )


def lag_klubb(t: Turnering) -> str:
    if t.topp:
        liste = "".join(lag_par(p, i == 0) for i, p in enumerate(t.topp))
        innhold = f'<ol class="pall">{liste}</ol>'
        if t.hcp_topp:
            hcp = "".join(lag_par(p, False, vis_sim=False) for p in t.hcp_topp)
            innhold = (f'<h4 class="liste">Scratch</h4>{innhold}'
                       f'<h4 class="liste">Med handikap</h4><ol class="pall hcp">{hcp}</ol>')
    else:
        grunn = f": {e(t.feil)}" if t.feil else ""
        innhold = f'<p class="feil">Resultatet kunne ikke leses{grunn}. Se resultatlisten på bridge.no.</p>'
    detaljer = [e(t.navn)]
    if t.antall:
        detaljer.append(e(t.antall))
    if t.simultan:
        detaljer.append("spilt som simultan")
    return f"""
        <article class="klubb">
          <h3>{e(t.klubbnavn)}</h3>
          <p class="turnering">{", ".join(detaljer)}</p>
          {innhold}
          <a class="lenke" href="{e(t.url)}" target="_blank" rel="noopener">Se hele resultatlisten</a>
        </article>"""


def lag_simultan(sim: Simultan, rader: list[SimRad]) -> str:
    li = "".join(
        f'<li class="par{" vinner" if r.plass == 1 else ""}">'
        f'<span class="plass">{r.plass}</span>'
        f'<span class="navn">{e(penere_navn(r.navn))}<span class="simplass">{e(r.klubb)}</span></span>'
        f'<span class="score"><span class="tall">{e(r.prosent)}</span><span class="enhet">%</span></span>'
        f"</li>"
        for r in rader
    )
    return f"""
    <section class="simultan" aria-labelledby="sim-{sim.dato.isoformat()}">
      <h2 id="sim-{sim.dato.isoformat()}">Aust-Agder i simultanen {e(dato_lang(sim.dato))}</h2>
      <p class="turnering">Beste par fra kretsen blant {sim.antall_par} par i hele landet. Plass er samlet plassering.</p>
      <ol class="pall">{li}</ol>
      <a class="lenke" href="{e(sim.url)}" target="_blank" rel="noopener">Se hele simultanlisten</a>
    </section>"""


def lag_missklikk(plasser: list[MkPlass] | None) -> str:
    if not plasser:              # ingen å vise, eller hentingen feilet
        return ""
    if plasser:
        poster = []
        for x in plasser:
            vinner = any(p.plass == "1" for _, p in x.plasser)
            plass_linjer = "".join(
                f'<li><span class="mk-nr">{e(p.plass)}. plass</span> '
                f'{"scratch" if liste == "Scratch" else "med handikap"}, '
                f'<span class="mk-score">{e(p.score)}</span></li>'
                for liste, p in x.plasser)
            lokale = "; ".join(e(l.navn) + (f", {e(l.klubb)}" if l.klubb else "") for l in x.lokale)
            detaljer = e(x.turnering) + (f", {e(x.antall)}" if x.antall else "")
            poster.append(f"""
        <li class="mk{" vinner" if vinner else ""}">
          <p class="mk-tid">{e(dato_lang(x.dato).capitalize())}: <a href="{e(x.url)}" target="_blank" rel="noopener">{detaljer}</a></p>
          <p class="mk-navn">{e(penere_navn(x.navn))}</p>
          <ul class="mk-plasser">{plass_linjer}</ul>
          <p class="mk-lokal">{lokale}</p>
        </li>""")
        innhold = f'<ul class="mk-liste">{"".join(poster)}\n      </ul>'
    return f"""
    <section class="missklikk" aria-labelledby="missklikk">
      <h2 id="missklikk">Aust-Agder i Missklikk</h2>
      {innhold}
      <a class="lenke" href="{MISSKLIKK_LISTE}" target="_blank" rel="noopener">Se alle resultater i Missklikk</a>
    </section>"""


def lag_html(turneringer: list[Turnering], simultaner: list[tuple[Simultan, list[SimRad]]],
             utelatt: list[str], naa: dt.datetime, missklikk: list[MkPlass] | None = None,
             hcp: HcpForbedring | None = None, uflaks: HcpForbedring | None = None) -> str:
    def tall(v: float) -> str:
        return f"{v:.1f}".replace(".", ",")

    def periode(x: HcpForbedring) -> str:
        if x.start.month == x.slutt.month:
            return f"{x.start.day}.–{x.slutt.day}. {MANEDER[x.slutt.month - 1]}"
        return f"{x.start.day}. {MANEDER[x.start.month - 1]}–{x.slutt.day}. {MANEDER[x.slutt.month - 1]}"

    uflaks_html = ""
    if uflaks:
        klubb = f'<span class="uflaks-klubb">{e(uflaks.medlem.klubb)}</span>' if uflaks.medlem.klubb else ""
        uflaks_html = f"""
    <aside class="uflaks" aria-labelledby="uflaks-tittel">
      <h2 id="uflaks-tittel">Ukens uflaks</h2>
      <p class="uflaks-navn">{e(uflaks.medlem.navn)}{klubb}</p>
      <p>Handikap fra {tall(uflaks.fra)} til {tall(uflaks.til)}, {periode(uflaks)}. Bedre kort neste uke!</p>
    </aside>"""
    # Ukens høyeste prosent (bare turneringer med prosent kan sammenlignes)
    beste = None
    for t in turneringer:
        if t.topp:
            v = prosent_verdi(t.topp[0].score)
            if v is not None and (beste is None or v > beste[0]):
                beste = (v, t)
    ingress = ""
    if beste:
        t = beste[1]
        ingress = (f'<p class="ukens-beste">Høyeste score denne uka: '
                   f'<strong>{e(penere_navn(t.topp[0].navn))}</strong>, '
                   f'<span class="rod">{e(t.topp[0].score)}</span> i {e(t.klubbnavn)} {e(dato_lang(t.dato))}.</p>')
    if hcp:
        klubb = f", {e(hcp.medlem.klubb)}" if hcp.medlem.klubb else ""
        ingress += (f'<p class="ukens-beste">Største handikapforbedring {periode(hcp)}: '
                    f'<strong>{e(hcp.medlem.navn)}</strong>{klubb}, '
                    f'fra {tall(hcp.fra)} til <span class="rod">{tall(hcp.til)}</span>.</p>')

    # Grupper per spilledag, nyeste først
    dager: dict[dt.date, list[Turnering]] = {}
    for t in turneringer:
        dager.setdefault(t.dato, []).append(t)
    seksjoner = []
    for dato in sorted(dager, reverse=True):
        klubber = "".join(lag_klubb(t) for t in dager[dato])
        seksjoner.append(f"""
    <section class="dag" aria-labelledby="dag-{dato.isoformat()}">
      <h2 class="dagnavn" id="dag-{dato.isoformat()}">
        <span class="ukedag">{UKEDAGER[dato.weekday()].capitalize()}</span>
        <span class="dato">{dato.day}. {MANEDER[dato.month - 1]}</span>
      </h2>
      <div class="klubber">{klubber}
      </div>
    </section>""")

    sim_html = "".join(lag_simultan(s, r) for s, r in simultaner if r)
    tom = "" if seksjoner else \
        f'<p class="feil">Ingen klubber har lagt inn resultater de siste {MAX_ALDER_DAGER} dagene.</p>'
    utelatt_html = (f'<p class="utelatt">Ikke spilt de siste {MAX_ALDER_DAGER} dagene: '
                    f'{e(", ".join(utelatt))}.</p>') if utelatt else ""
    uke = naa.isocalendar()[1]

    return f"""<!doctype html>
<html lang="no">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ukens bridgeresultater – Aust-Agder</title>
<meta name="description" content="De tre beste i siste turnering i hver bridgeklubb i Aust-Agder, oppdatert hver natt.">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Atkinson+Hyperlegible+Next:wght@400;600;700&family=Young+Serif&display=swap" rel="stylesheet">
<style>
  :root {{
    --papir: #f6f8fb;      /* kjølig hvit, som sørlandshus */
    --flate: #ffffff;
    --blekk: #14213d;      /* dyp marineblå */
    --dempet: #5a6782;
    --sjo: #2f6690;        /* sjøblå: lenker og simultan */
    --hjerte: #b3122e;     /* hjerterød: vinnere */
    --hjerte-bg: #fbeef0;
    --linje: #d8dee8;
    --serif: "Young Serif", Georgia, serif;
    --sans: "Atkinson Hyperlegible Next", "Segoe UI", system-ui, sans-serif;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      --papir: #0e1726; --flate: #152137; --blekk: #e8edf5; --dempet: #9fabc2;
      --sjo: #8cbbe0; --hjerte: #ff7a8c; --hjerte-bg: #2a1a26; --linje: #26344f;
    }}
  }}
  * {{ box-sizing: border-box; }}
  html {{ -webkit-text-size-adjust: 100%; }}
  body {{
    margin: 0; background: var(--papir); color: var(--blekk);
    font: 17px/1.5 var(--sans); font-variant-numeric: tabular-nums;
  }}
  a {{ color: var(--sjo); text-underline-offset: 3px; }}
  a:focus-visible {{ outline: 3px solid var(--sjo); outline-offset: 2px; border-radius: 2px; }}

  .side {{ max-width: 1180px; margin: 0 auto; padding: 0 20px 64px; }}

  /* Toppen */
  .topp {{ padding: 56px 0 40px; border-bottom: 2px solid var(--blekk); margin-bottom: 8px; }}
  .farger {{ font-size: 1.4rem; letter-spacing: .3em; margin: 0 0 14px; }}
  .farger .r {{ color: var(--hjerte); }}
  h1 {{
    font: 400 clamp(2.5rem, 7vw, 4.6rem)/1.02 var(--serif); margin: 0;
    letter-spacing: -0.015em; max-width: 14ch;
  }}
  .oppdatert {{ margin: 16px 0 0; color: var(--dempet); font-size: 1.05rem; }}
  .ukens-beste {{ margin: 18px 0 0; font-size: 1.15rem; max-width: 60ch; }}
  .rod {{ color: var(--hjerte); font-weight: 700; white-space: nowrap; }}
  .topp {{ display: grid; grid-template-columns: 1fr auto; gap: 24px 48px; align-items: start; }}

  /* Ukens uflaks: dempet og vennlig, ikke uthevet */
  .uflaks {{
    width: 250px; margin-top: 8px; padding: 16px 18px; color: var(--dempet); font-size: .95rem;
    border: 1px dashed var(--linje); border-radius: 10px; transform: rotate(1.2deg);
  }}
  .uflaks h2 {{ font: 400 1.15rem/1.2 var(--serif); color: var(--blekk); margin: 0 0 6px; }}
  .uflaks h2::before {{ content: "♣ "; }}
  .uflaks p {{ margin: 0; }}
  .uflaks-navn {{ color: var(--blekk); font-weight: 700; margin-bottom: 4px !important; }}
  .uflaks-klubb {{ display: block; font-weight: 400; color: var(--dempet); }}

  /* Én spilledag */
  .dag {{
    display: grid; grid-template-columns: 170px 1fr; gap: 0 32px;
    padding: 32px 0; border-bottom: 1px solid var(--linje);
  }}
  .dagnavn {{ margin: 0; font-weight: 400; }}
  .dagnavn span {{ display: block; }}
  .ukedag {{ font: 400 1.6rem/1.1 var(--serif); }}
  .dato {{ color: var(--dempet); font-size: 1rem; margin-top: 4px; }}
  @media (min-width: 760px) {{
    .dagnavn {{ position: sticky; top: 20px; align-self: start; }}
  }}
  .klubber {{ display: grid; gap: 36px 40px; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); }}

  /* Én klubb */
  .klubb h3 {{ font: 700 1.25rem/1.25 var(--sans); margin: 0; }}
  .turnering {{ margin: 2px 0 12px; color: var(--dempet); }}
  .pall {{ list-style: none; margin: 0 0 10px; padding: 0; }}
  .par {{
    display: grid; grid-template-columns: 2.2rem 1fr auto; gap: 4px 12px;
    align-items: baseline; padding: 7px 0;
  }}
  .par + .par {{ border-top: 1px solid var(--linje); }}
  .plass {{ color: var(--dempet); font-weight: 700; }}
  .navn {{ min-width: 0; }}
  .score {{ white-space: nowrap; text-align: right; }}
  .enhet {{ color: var(--dempet); font-size: .85em; margin-left: .3em; }}
  .simplass {{ display: block; color: var(--sjo); font-size: .9rem; }}

  .par.vinner {{
    background: var(--hjerte-bg); border-radius: 6px;
    padding: 12px 14px 12px 0; margin-bottom: 2px;
  }}
  .par.vinner + .par {{ border-top: 0; }}
  .vinner .plass {{ color: var(--hjerte); text-align: center; }}
  .vinner .navn {{ font: 400 1.35rem/1.25 var(--serif); }}
  .vinner .simplass {{ font-family: var(--sans); }}
  .vinner .tall {{ color: var(--hjerte); font-weight: 700; font-size: 1.45rem; }}
  .vinner .enhet {{ color: var(--hjerte); }}

  .liste {{ font: 600 .95rem/1.3 var(--sans); color: var(--dempet); margin: 14px 0 4px; }}
  .liste:first-of-type {{ margin-top: 4px; }}
  .hcp .par {{ padding: 5px 0; font-size: .95rem; }}

  .lenke {{ font-size: .95rem; }}

  /* Simultan */
  .simultan {{
    margin-top: 40px; padding: 28px; background: var(--flate);
    border-left: 4px solid var(--sjo); border-radius: 0 8px 8px 0;
  }}
  .simultan h2 {{ font: 400 1.6rem/1.2 var(--serif); margin: 0; }}
  .simultan .vinner {{ background: transparent; }}

  /* Missklikk */
  .missklikk {{
    margin-top: 40px; padding: 28px; background: var(--flate);
    border-left: 4px solid var(--hjerte); border-radius: 0 8px 8px 0;
  }}
  .missklikk h2 {{ font: 400 1.6rem/1.2 var(--serif); margin: 0; }}
  .missklikk > .turnering {{ max-width: 70ch; }}
  .mk-liste {{
    list-style: none; margin: 8px 0 14px; padding: 0;
    display: grid; gap: 0 40px; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  }}
  .mk {{ padding: 14px 0; border-top: 1px solid var(--linje); }}
  .mk p {{ margin: 0; }}
  .mk-tid {{ color: var(--dempet); font-size: .95rem; }}
  .mk-navn {{ font-weight: 700; margin-top: 2px !important; }}
  .mk.vinner .mk-navn {{ font: 400 1.35rem/1.25 var(--serif); color: var(--hjerte); }}
  .mk-plasser {{ list-style: none; margin: 2px 0; padding: 0; }}
  .mk-nr {{ font-weight: 700; }}
  .mk.vinner .mk-nr {{ color: var(--hjerte); }}
  .mk-score {{ white-space: nowrap; }}
  .mk-lokal {{ color: var(--sjo); font-size: .9rem; }}

  .feil {{ color: var(--dempet); font-style: italic; }}
  .utelatt {{ color: var(--dempet); margin-top: 32px; }}
  footer {{ color: var(--dempet); font-size: .95rem; margin-top: 12px; }}

  @media (max-width: 759px) {{
    body {{ font-size: 16px; }}
    .side {{ padding: 0 16px 48px; }}
    .topp {{ padding: 36px 0 28px; grid-template-columns: 1fr; }}
    .uflaks {{ width: auto; transform: none; }}
    .dag {{ grid-template-columns: 1fr; padding: 24px 0; }}
    .klubber {{ grid-template-columns: 1fr; gap: 32px; }}
    .dagnavn {{ margin-bottom: 16px; display: flex; align-items: baseline; gap: 10px; }}
    .dato {{ margin-top: 0; }}
    .vinner .navn {{ font-size: 1.2rem; }}
    .simultan, .missklikk {{ padding: 20px 16px; }}
    .mk-liste {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<main class="side">
  <header class="topp">
    <div class="topp-tekst">
      <p class="farger" aria-hidden="true">♠<span class="r">♥</span><span class="r">♦</span>♣</p>
      <h1>Ukens bridgeresultater</h1>
      <p class="oppdatert">Aust-Agder, uke {uke}. Oppdatert {e(oppdatert_tekst(naa))}.</p>
      {ingress}
    </div>{uflaks_html}
  </header>
  {tom}{"".join(seksjoner)}
  {lag_missklikk(missklikk)}
  {sim_html}
  {utelatt_html}
  <footer>Resultatene hentes fra <a href="https://www.bridge.no" target="_blank" rel="noopener">bridge.no</a>.
  Klubblisten kommer fra <a href="{KRETS_URL}" target="_blank" rel="noopener">NBF Aust-Agder</a>.</footer>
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
        h1, antall, topp, hcp_topp = les_klubbresultat(klubbnr, nokkel)
        t.navn = h1 or t.navn
        t.antall, t.topp, t.hcp_topp = antall, topp, hcp_topp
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

    # Sperre: svarer ikke bridge.no for de fleste klubbene, er det et driftsavbrudd.
    # Da avbrytes kjøringen, og forrige publiserte side blir stående.
    feilet = [navn for (_, navn), t in resultater if t is FEILET]
    if len(feilet) > len(klubber) // 2:
        print(f"\nAVBRUTT: bridge.no svarte ikke for {len(feilet)} av {len(klubber)} klubber. "
              "Siden er ikke oppdatert.")
        return 1

    aktive: list[Turnering] = []
    utelatt: list[str] = []
    for (nr, navn), t in resultater:
        if t is FEILET:
            t = None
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

    print("Henter kretsens medlemsliste …")
    try:
        medlemmer = hent_kretsmedlemmer()
        print(f"  {len(medlemmer)} medlemmer")
    except Exception as ex:  # noqa: BLE001
        print(f"  ! Klarte ikke hente medlemslisten: {ex}")
        medlemmer = {}

    print("Henter handikaphistorikk …")
    hcp, uflaks = ukens_hcp_endringer(medlemmer, idag) if medlemmer else (None, None)
    for tittel, x in (("Forbedring", hcp), ("Uflaks", uflaks)):
        if x:
            print(f"  ✓ {tittel}: {x.medlem.navn} {x.fra} → {x.til} ({x.turneringer} turneringer)")

    print("Henter Missklikk …")
    missklikk: list[MkPlass] | None
    try:
        if not medlemmer:
            raise RuntimeError("mangler medlemsliste")
        missklikk = missklikk_plasser(idag, medlemmer, klubbnavn)
        for x in missklikk:
            plasser = ", ".join(f"{p.plass}. {l.lower()}" for l, p in x.plasser)
            print(f"  ✓ {x.dato:%d.%m} {x.turnering}: {x.navn} ({plasser})")
    except Exception as ex:  # noqa: BLE001
        print(f"  ! Klarte ikke hente Missklikk: {ex}")
        missklikk = None

    norsk = str.maketrans({"æ": "{", "ø": "|", "å": "}", "Æ": "{", "Ø": "|", "Å": "}"})
    aktive.sort(key=lambda t: (-t.dato.toordinal(), t.klubbnavn.lower().translate(norsk)))
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(lag_html(aktive, sim_bokser, utelatt, naa, missklikk, hcp, uflaks), encoding="utf-8")
    print(f"\nSkrev {OUTPUT}")
    return 0


FEILET = object()  # markør for klubber der hentingen feilet


def safe(fn, *args):
    try:
        return fn(*args)
    except Exception as ex:  # noqa: BLE001
        print(f"  ! Feil for {args[1] if len(args) > 1 else args}: {ex}")
        return FEILET


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
