"""Je eigen spots en reacties verzamelen als testmateriaal voor Spotvervanger.

De tests van Spotvervanger gebruiken vooral berichten die de tests zelf maken. Berichten zoals andere programma's
(Spotnet, Spotweb) ze echt op Usenet zetten, zeggen meer. Dit hulpje verzamelt daarvoor alleen je eigen berichten:

  * de spots die je zelf hebt geplaatst (met Spotvervanger, of met een ander programma onder dezelfde naam of
    met dezelfde sleutel), en de intrekberichten daarvan;
  * je eigen reacties onder die eigen spots.

Het leest je database (alleen lezen), haalt precies die berichten nog een keer op bij je Usenet-server en zet ze in
één bestand. Er wordt niets geplaatst, gewijzigd of gewist.

In het bestand komt alleen wat al openbaar op Usenet staat: afzender, onderwerp, datum, de koppen van Spotnet (met
de handtekening) en bij reacties de tekst. Er komt niet in: je Usenet-server, gebruikersnaam en wachtwoord, de
gegevens van je downloadprogramma, je sleutel, en koppen waaruit je provider of verbinding blijkt (Path, X-Trace en
dergelijke; daarvan staat alleen de naam erin). Een bericht dat niet van jou blijkt te zijn, wordt overgeslagen.

Gebruik (met de Python van Spotvervanger zelf, vanuit de hoofdmap):

    python -I eigen_berichten.py [map met spots.db] [uitvoerbestand] [extra naam ...]
"""
from __future__ import annotations

import json
import socket
import sqlite3
import ssl
import sys
import time
from email.header import decode_header, make_header
from pathlib import Path

SPOT_GROUP, COMMENT_GROUP = "free.pt", "free.usenet"
MAX_SPOTS, MAX_COMMENTS = 12, 12
PER_REASON = 6                      # hooguit zoveel spots per reden (zo komt er van elke soort iets mee)
MAX_LINE, MAX_ARTICLE = 1 << 20, 512 << 10
MAX_NAME_HEADER = 2000              # een langere From-kop wordt niet ontcijferd (kost alleen rekentijd)
TIMEOUT = 30.0
FORMAT = 1

# Koppen die meegaan. Alles wat hier niet onder valt (Path, X-Trace, NNTP-Posting-Host, Organization, ...) gaat
# niet mee: daar kan je provider of je verbinding uit blijken, en de app gebruikt ze niet.
KEEP = {"from", "subject", "date", "message-id", "newsgroups", "references", "content-type",
        "content-transfer-encoding", "mime-version", "lines", "x-newsreader", "user-agent", "x-no-archive"}
KEEP_PREFIX = ("x-xml", "x-user-", "x-info")
NEVER = {"x-user-gravatar"}         # een kenmerk van een mailadres

OWN, SAME_KEY, SAME_NAME = "zelf geplaatst met Spotvervanger", "zelfde sleutel", "zelfde naam"


class Stop(Exception):
    """Een melding voor wie het hulpje start."""


# --- de database (alleen lezen) ---
def open_db(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise Stop(f"Geen database gevonden: {path}")
    try:
        c = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        c.execute("SELECT 1 FROM settings LIMIT 1").fetchall()
    except sqlite3.Error:
        c = sqlite3.connect(str(path), timeout=30)
        c.execute("PRAGMA query_only=ON")
    c.row_factory = sqlite3.Row
    return c


def settings(c: sqlite3.Connection) -> dict:
    out = {}
    for key, value in c.execute("SELECT key, value FROM settings"):
        try:
            out[key] = json.loads(value)
        except (TypeError, ValueError):
            out[key] = value
    return out


def bare(mid: str) -> str:
    return str(mid or "").strip().strip("<>")


def choose(c: sqlite3.Connection, names: set[str], notes: list[str]) -> tuple[list[dict], list[dict], list[str]]:
    """Welke spots, reacties en intrekberichten van jou zijn. Geeft (spots, reacties, message-id's van
    intrekberichten)."""
    cols = "id, messageid, artnum, title, poster, hidden, sig, stamp"
    found: dict[str, dict] = {}
    withdrawals: list[str] = []
    spotters: set[str] = set()

    def add(row, why: str) -> None:
        found.setdefault(bare(row["messageid"]), {**dict(row), "why": why})

    try:
        own = c.execute("SELECT messageid, withdraw_id, demo, spotter FROM own_spots ORDER BY posted_at DESC").fetchall()
    except sqlite3.Error as e:
        own = []
        notes.append(f"own_spots niet te lezen ({type(e).__name__})")
    for r in own:
        if r["demo"]:
            continue  # een proefspot uit de demo staat niet op Usenet
        if r["spotter"]:
            spotters.add(str(r["spotter"]))
        mid = bare(r["messageid"])
        row = c.execute(f"SELECT {cols} FROM spots WHERE messageid IN (?, ?)", (mid, f"<{mid}>")).fetchone()
        add(row if row is not None else {"id": 0, "messageid": mid, "artnum": 0, "title": "", "poster": "",
                                         "hidden": 0, "sig": 0, "stamp": 0}, OWN)
        if r["withdraw_id"]:
            withdrawals.append(bare(r["withdraw_id"]))
    if spotters:
        try:
            marks = ",".join("?" * len(spotters))
            keys = c.execute(f"SELECT id, first, last FROM spot_keys WHERE spotter IN ({marks})",
                             sorted(spotters)).fetchall()
            for key in keys:
                # Alleen tussen de oudste en de nieuwste spot van deze sleutel zoeken (het nummer van een spot
                # begint met zijn tijdstip): zo hoeft niet de hele database gelezen te worden
                lo, hi = (int(key["first"]) << 20, (int(key["last"]) + 1) << 20) if key["last"] else (0, 1 << 62)
                for row in c.execute(f"SELECT {cols} FROM spots WHERE id >= ? AND id < ? AND key_id = ? "
                                     "ORDER BY id DESC LIMIT 50", (lo, hi, key["id"])):
                    add(row, SAME_KEY)
        except sqlite3.Error as e:
            notes.append(f"zoeken op sleutel lukte niet ({type(e).__name__})")
    for name in sorted(names):
        try:
            for row in c.execute(f"SELECT {cols} FROM spots WHERE poster = ? COLLATE NOCASE ORDER BY id DESC LIMIT 50",
                                 (name,)):
                add(row, SAME_NAME)
        except sqlite3.Error as e:
            notes.append(f"zoeken op naam lukte niet ({type(e).__name__})")

    spots: list[dict] = []
    for why in (OWN, SAME_KEY, SAME_NAME):
        mine = sorted((s for s in found.values() if s["why"] == why), key=lambda s: -int(s["id"] or 0))
        spots += mine[:PER_REASON]
    spots = spots[:MAX_SPOTS]

    comments: list[dict] = []
    for s in spots:
        if not s["id"]:
            continue
        try:
            rows = c.execute("SELECT spot_id, id, artnum, poster FROM comments WHERE spot_id = ? ORDER BY id DESC",
                             (s["id"],)).fetchall()
        except sqlite3.Error as e:
            notes.append(f"reacties niet te lezen ({type(e).__name__})")
            break
        for r in rows:
            if str(r["poster"] or "").strip().lower() in names and r["artnum"]:
                comments.append({**dict(r), "spot": bare(s["messageid"])})
    return spots, comments[:MAX_COMMENTS], withdrawals[:MAX_SPOTS]


# --- Usenet (alleen lezen) ---
class Server:
    def __init__(self, host: str, port: int, use_ssl: bool, user: str, password: str):
        raw = socket.create_connection((host, port), timeout=TIMEOUT)
        if use_ssl:
            raw = self._context().wrap_socket(raw, server_hostname=host)
        self.sock, self.f = raw, raw.makefile("rb")
        code, _ = self._resp()
        if code not in (200, 201):
            raise Stop(f"De Usenet-server weigert de verbinding (antwoord {code}).")
        if user:
            code, _ = self.cmd("AUTHINFO USER " + user)
            if code == 381:
                code, _ = self.cmd("AUTHINFO PASS " + password)
            if code != 281:
                raise Stop(f"Inloggen bij de Usenet-server lukt niet (antwoord {code}).")

    @staticmethod
    def _context() -> ssl.SSLContext:
        try:  # zoals de app zelf (kent ook de certificaten die de app meeneemt)
            from spotapp import runtime
            ctx = runtime.ssl_context()
        except Exception:  # noqa: BLE001 - los van de app gestart
            ctx = ssl.create_default_context()
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # standaard al zo; hier vastgelegd, zoals in spotapp/nntp.py
        return ctx

    def _line(self) -> bytes:
        line = self.f.readline(MAX_LINE + 1)
        if not line or len(line) > MAX_LINE:
            raise OSError("verbinding verbroken of regel te lang")
        return line.rstrip(b"\r\n")

    def _resp(self) -> tuple[int, str]:
        line = self._line().decode("latin-1")
        return (int(line[:3]) if line[:3].isdigit() else 0), line[4:]

    def cmd(self, text: str) -> tuple[int, str]:
        self.sock.sendall(text.encode("utf-8") + b"\r\n")
        return self._resp()

    def lines(self) -> list[bytes]:
        out, size = [], 0
        while True:
            line = self._line()
            if line == b".":
                return out
            if line.startswith(b".."):
                line = line[1:]
            size += len(line) + 2
            if size > MAX_ARTICLE:
                raise OSError("bericht te groot")
            out.append(line)

    def group(self, name: str) -> bool:
        return self.cmd("GROUP " + name)[0] == 211

    def overview(self, num: int) -> bytes | None:
        code, _ = self.cmd(f"XOVER {num}-{num}")
        if code != 224:
            return None
        got = self.lines()
        return got[0] if len(got) == 1 else None

    def article(self, ref: str) -> list[bytes] | int:
        """Het hele bericht (regels), of de code waarmee de server het weigert (430: bestaat niet meer)."""
        code, _ = self.cmd("ARTICLE " + ref)
        return self.lines() if code == 220 else code

    def close(self) -> None:
        try:
            self.sock.sendall(b"QUIT\r\n")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def split(article: list[bytes]) -> tuple[list[bytes], list[bytes]]:
    cut = article.index(b"") if b"" in article else len(article)
    return article[:cut], article[cut + 1:]


def header(head: list[bytes], name: str) -> str:
    """De waarde van een kop (de eerste; vervolgregels erbij)."""
    want, out, inside = name.lower().encode() + b":", [], False
    for line in head:
        if line[:1] in (b" ", b"\t"):
            if inside:
                out.append(line.strip())
            continue
        if inside:
            break
        if line.lower().startswith(want):
            out.append(line[len(want):].strip())
            inside = True
    return b" ".join(out).decode("latin-1")


def keep_headers(head: list[bytes]) -> tuple[list[bytes], list[str]]:
    """Alleen de koppen die meegaan (met hun vervolgregels); van de rest alleen de naam."""
    kept, dropped, keeping = [], [], False
    for line in head:
        if line[:1] in (b" ", b"\t"):
            if keeping:
                kept.append(line)
            continue
        name = line.split(b":", 1)[0].decode("latin-1").strip().lower()
        keeping = name not in NEVER and (name in KEEP or name.startswith(KEEP_PREFIX))
        if keeping:
            kept.append(line)
        elif name and name not in dropped:
            dropped.append(name)
    return kept, dropped


def sender(from_value: str) -> str:
    """De naam uit een From-kop ('naam <adres>'), gelezen zoals de app hem leest (sinds 10.1.1): als UTF-8 en anders
    als Windows-1252, met MIME-woorden (=?utf-8?B?...?=) ontcijferd. from_value is de kop met één teken per byte
    (zie header). Tot 10.1 bleef het daarbij: een naam met een accent die een ander programma als UTF-8 of als
    MIME-woord plaatst, werd dan niet herkend, en die berichten werden overgeslagen."""
    raw = from_value.encode("latin-1", "replace")
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        value = raw.decode("cp1252", "replace")
    if "=?" in value and len(value) <= MAX_NAME_HEADER:
        try:
            value = str(make_header(decode_header(value)))
        except Exception:  # noqa: BLE001 - niet te ontcijferen: dan de tekst zoals hij binnenkwam
            pass
    return value.split("<", 1)[0].strip().strip('"').strip().lower()


def text(lines: list[bytes]) -> list[str]:
    """Regels als tekst waarin elke byte één teken is (latin-1): zo komt het bericht er byte voor byte gelijk uit."""
    return [line.decode("latin-1") for line in lines]


def packed(article: list[bytes], overview: bytes | None = None, **extra) -> dict:
    head, body = split(article)
    kept, dropped = keep_headers(head)
    out = {**extra, "head": text(kept), "body": text(body), "dropped": dropped}
    if overview is not None:
        out["overview"] = overview.decode("latin-1")
    return out


def collect(srv: Server, spots: list[dict], comments: list[dict], withdrawals: list[str], names: set[str],
            notes: list[str], say=print) -> dict:
    out = {"spots": [], "comments": [], "withdrawals": []}
    if spots or withdrawals:
        if not srv.group(SPOT_GROUP):
            raise Stop(f"De Usenet-server kent de groep {SPOT_GROUP} niet.")
    for s in spots:
        mid, num = bare(s["messageid"]), int(s["artnum"] or 0)
        overview = srv.overview(num) if num else None
        got = srv.article(str(num)) if num else 0
        if isinstance(got, int) or bare(header(split(got)[0], "message-id")) != mid:
            overview, got = None, srv.article(f"<{mid}>")  # het nummer is van een andere server: dan op message-id
        if isinstance(got, int):
            notes.append(f"spot niet meer op de server (antwoord {got})")
            continue
        head = split(got)[0]
        if bare(header(head, "message-id")) != mid:
            notes.append("spot overgeslagen: ander bericht dan gevraagd")
            continue
        if s["why"] == SAME_NAME and sender(header(head, "from")) not in names:
            notes.append("spot overgeslagen: andere afzender")
            continue
        out["spots"].append(packed(got, overview, why=s["why"], hidden=int(s["hidden"] or 0), sig=int(s["sig"] or 0)))
        say(f"  spot: {s['title'] or mid}")
    for mid in withdrawals:
        got = srv.article(f"<{mid}>")
        if isinstance(got, int) or bare(header(split(got)[0], "message-id")) != mid:
            notes.append("intrekbericht niet meer op de server")
            continue
        out["withdrawals"].append(packed(got))
        say("  intrekbericht van een eigen spot")
    if comments:
        if not srv.group(COMMENT_GROUP):
            notes.append(f"de Usenet-server kent de groep {COMMENT_GROUP} niet")
            comments = []
    for r in comments:
        num = int(r["artnum"])
        overview, got = srv.overview(num), srv.article(str(num))
        if isinstance(got, int):
            notes.append(f"reactie niet meer op de server (antwoord {got})")
            continue
        head, body = split(got)
        # Alleen als dit echt jouw reactie onder jouw spot is (het nummer kan van een andere server komen)
        if sender(header(head, "from")) not in names or r["spot"] not in header(head, "references"):
            notes.append("reactie overgeslagen: niet van jou of niet bij deze spot")
            continue
        out["comments"].append(packed(got, overview, spot=r["spot"]))
        first = next((line for line in body if line.strip()), b"").decode("utf-8", "replace")
        say(f"  reactie: {first[:60]}")
    return out


def run(data: Path, target: Path, extra_names: list[str], say=print) -> dict:
    c = open_db(data / "spots.db")
    try:
        s = settings(c)
        names = {str(n).strip().lower() for n in [s.get("spot_name"), s.get("comment_name"), *extra_names]
                 if str(n or "").strip()}
        notes: list[str] = []
        spots, comments, withdrawals = choose(c, names, notes)
    finally:
        c.close()
    if not spots:
        raise Stop("In deze database staan geen eigen spots. Start dit in de map van de Spotvervanger die je "
                   "dagelijks gebruikt.")
    host, user = str(s.get("nntp_host") or "").strip(), str(s.get("nntp_user") or "").strip()
    if not host or not user:
        raise Stop("In deze Spotvervanger is nog geen Usenet-server ingesteld.")
    say(f"{len(spots)} eigen spots en {len(comments)} eigen reacties gevonden. Ophalen bij je Usenet-server...")
    try:
        srv = Server(host, int(s.get("nntp_port") or 563), bool(s.get("nntp_ssl", True)), user,
                     str(s.get("nntp_pass") or ""))
    except OSError as e:
        raise Stop(f"Geen verbinding met je Usenet-server ({type(e).__name__}). Blokkeert een virusscanner of "
                   "firewall dit programma?") from None
    try:
        out = collect(srv, spots, comments, withdrawals, names, notes, say)
    except OSError as e:
        raise Stop(f"De verbinding met je Usenet-server viel weg ({type(e).__name__}). Probeer het nog eens.") from None
    finally:
        srv.close()
    result = {"format": FORMAT, "made": time.strftime("%Y-%m-%d", time.gmtime()), **out, "notes": notes}
    target.write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):  # een titel met een bijzonder teken mag het hulpje niet stoppen
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    here = Path(__file__).resolve().parent
    data = Path(argv[1]) if len(argv) > 1 else here / "data"
    target = Path(argv[2]) if len(argv) > 2 else here / "eigen-berichten.json"
    try:
        result = run(data, target, argv[3:])
    except Stop as e:
        print("\n" + str(e))
        return 1
    except sqlite3.Error as e:
        print(f"\nDe database is niet te lezen ({type(e).__name__}: {e}).")
        return 1
    print(f"\nKlaar: {len(result['spots'])} spots, {len(result['comments'])} reacties en "
          f"{len(result['withdrawals'])} intrekberichten staan in\n  {target}")
    for note in result["notes"]:
        print("  let op: " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
