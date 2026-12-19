"""Een kleine nep-NNTP-server voor tests (pipelining, meerdere groepen, ARTICLE op message-id of nummer)."""
import fnmatch
import socketserver
import threading
import time


class FakeNNTPServer:
    def __init__(self, group: str, overview: list[dict], heads: dict[str, list[str]], bodies: dict[str, bytes],
                 groups: dict[str, list[dict]] | None = None):
        """overview: berichten van `group`; groups: extra groepen {naam: overview}.
        Een overview-regel: {num, subject, from, date, mid, refs?}."""
        self.groups = {group: overview, **(groups or {})}
        self.group, self.overview, self.heads, self.bodies = group, overview, heads, bodies
        self.commands: list[str] = []
        self.disabled: set[str] = set()   # commando's die deze server 'niet kent' (bijv. {"XPAT"})
        self.empty: set[str] = set()      # commando's die wel 'werken' maar nooit iets opleveren
        self.withheld: set[int] = set()   # nummers die GROUP al meetelt, maar die XOVER (nog) niet geeft
        self.posted: list[list[bytes]] = []  # geplaatste berichten, regel voor regel (zonder dot-stuffing)
        self.post_reply: bytes | None = None  # antwoord op POST, bijv. b"440 posting not allowed"
        self.body_lines: dict[str, list[bytes]] = {}  # tekst van geplaatste berichten
        self.raw_heads: set[str] = set()  # geplaatste berichten: koppen byte voor byte terug (zoals een echte server)
        self.hang: set[str] = set()       # message-id's waarop de server stil blijft (en daarna ophangt)
        self.hang_seconds = 2.0
        self.head_replies: dict[str, bytes] = {}  # message-id: een eigen antwoord op HEAD, bijv. b"503 busy"
        self.connections = 0
        self._handlers: list = []
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def send(self, line: bytes):
                self.wfile.write(line + b"\r\n")

            def multi(self, lines: list[bytes]):
                for l in lines:
                    if l.startswith(b"."):
                        l = b"." + l
                    self.send(l)
                self.send(b".")

            def handle(self):
                outer.connections += 1
                outer._handlers.append(self)
                current = outer.group
                self.send(b"200 fake server ready")
                while True:
                    try:
                        raw = self.rfile.readline()
                    except OSError:
                        return
                    if not raw:
                        return
                    cmd = raw.decode().strip()
                    outer.commands.append(cmd)
                    up = cmd.upper()
                    if up.startswith("AUTHINFO USER"):
                        self.send(b"381 more")
                    elif up.startswith("AUTHINFO PASS"):
                        self.send(b"281 ok" if cmd.endswith("geheim") else b"481 nope")
                    elif up.startswith("GROUP"):
                        name = cmd.split()[1]
                        if name not in outer.groups:
                            self.send(b"411 no such group")
                            continue
                        current = name
                        nums = [o["num"] for o in outer.groups[name]] or [0]
                        self.send(f"211 {len(nums)} {min(nums)} {max(nums)} {name}".encode())
                    elif up.split()[0] in outer.disabled:
                        self.send(b"500 command not recognized")
                    elif up.startswith(("XHDR", "XPAT")):
                        parts = cmd.split()
                        field = {"references": "refs", "subject": "subject", "from": "from", "date": "date",
                                 "message-id": "mid"}.get(parts[1].lower())
                        a, b = (int(x) for x in parts[2].split("-"))
                        pats = parts[3:] if up.startswith("XPAT") else ["*"]
                        if field is None or (up.startswith("XPAT") and not pats):
                            self.send(b"501 syntax error")
                            continue
                        self.send(b"221 header follows")
                        lines = []
                        for o in outer.groups[current]:
                            if a <= o["num"] <= b:
                                v = o.get(field, "")
                                v = f"<{v}>" if field == "mid" else v
                                if up.split()[0] not in outer.empty and any(fnmatch.fnmatchcase(v, p) for p in pats):
                                    lines.append(f"{o['num']} {v}".encode())
                        self.multi(lines)
                    elif up.startswith("XOVER"):
                        rng = cmd.split()[1]
                        a, b = (int(x) for x in rng.split("-")) if "-" in rng else (int(rng), int(rng))
                        self.send(b"224 overview follows")
                        self.multi([f"{o['num']}\t{o['subject']}\t{o['from']}\t{o['date']}\t<{o['mid']}>\t"
                                    f"{o.get('refs', '')}\t1000\t10".encode("latin-1" if o.get("latin1") else "utf-8")
                                    for o in outer.groups[current] if a <= o["num"] <= b
                                    and o["num"] not in outer.withheld])
                    elif up.startswith(("HEAD", "BODY", "ARTICLE")):
                        verb = up.split()[0]
                        mid = cmd.split()[1].strip("<>")
                        if mid.isdigit():  # artikelnummer in de gekozen groep
                            mid = next((o["mid"] for o in outer.groups[current] if o["num"] == int(mid)), "")
                        if mid in outer.hang:
                            time.sleep(outer.hang_seconds)
                            return
                        if verb == "HEAD" and mid in outer.head_replies:
                            self.send(outer.head_replies[mid])
                            continue
                        has_head, has_body = mid in outer.heads, mid in outer.bodies
                        if (verb == "HEAD" and not has_head) or (verb == "BODY" and not has_body) or \
                                (verb == "ARTICLE" and not (has_head or has_body)):
                            self.send(b"430 no such article")
                            continue
                        data = outer.bodies.get(mid, b"")
                        body = outer.body_lines.get(mid) or [data[i:i + 900] for i in range(0, len(data), 900)]
                        head = [l.encode("latin-1" if mid in outer.raw_heads else "utf-8")
                                for l in outer.heads.get(mid, [])]
                        if verb == "HEAD":
                            self.send(b"221 head")
                            self.multi(head)
                        elif verb == "BODY":
                            self.send(b"222 body")
                            self.multi(body)
                        else:
                            self.send(b"220 article")
                            self.multi(head + [b""] + body)
                    elif up == "POST":
                        if outer.post_reply:
                            self.send(outer.post_reply)
                            continue
                        self.send(b"340 send article")
                        lines = []
                        while True:
                            raw = self.rfile.readline()
                            if not raw:
                                return
                            raw = raw.rstrip(b"\r\n")
                            if raw == b".":
                                break
                            lines.append(raw[1:] if raw.startswith(b"..") else raw)
                        outer.posted.append(lines)
                        self.send(outer.store_post(lines))
                    elif up.startswith("QUIT"):
                        self.send(b"205 bye")
                        return
                    else:
                        self.send(b"500 unknown")

        class Srv(socketserver.ThreadingTCPServer):
            allow_reuse_address = True
            daemon_threads = True

        self.server = Srv(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def store_post(self, lines: list[bytes]) -> bytes:
        """Zet een geplaatst bericht in de groep(en) uit Newsgroups, zoals een echte server."""
        if b"" not in lines:
            return b"441 no body"
        split = lines.index(b"")
        head = [x.decode("latin-1") for x in lines[:split]]
        hd = {k.strip().lower(): v.strip() for k, v in (h.split(":", 1) for h in head if ":" in h)}
        mid = hd.get("message-id", "").strip("<>")
        if not mid or mid in self.heads:
            return b"441 435 duplicate article"
        self.heads[mid], self.body_lines[mid] = head, lines[split + 1:]
        self.raw_heads.add(mid)
        self.bodies[mid] = b"\r\n".join(lines[split + 1:])
        for name in hd.get("newsgroups", "").split(","):
            ov = self.groups.get(name.strip())
            if ov is not None:
                ov.append({"num": max([o["num"] for o in ov] or [0]) + 1, "subject": hd.get("subject", ""),
                           "from": hd.get("from", ""), "date": hd.get("date", ""), "mid": mid,
                           "refs": hd.get("references", ""), "latin1": True})
        return b"240 article posted ok"

    def drop_connections(self):
        """Verbreek alle open verbindingen (zoals een server die inactieve verbindingen sluit)."""
        import socket
        for h in self._handlers:
            try:
                h.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                h.connection.close()
            except OSError:
                pass
        self._handlers.clear()

    def close(self):
        self.drop_connections()
        self.server.shutdown()
        self.server.server_close()
