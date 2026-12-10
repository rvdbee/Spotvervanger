"""Opstarter (sinds 9.4): start de app en start hem opnieuw na code 75, zoals start.bat onder Windows.

Nodig voor Docker, en later ook voor native Linux (10.0): zonder opstarter wordt een geïmporteerde database nooit
ingezet, want dat gebeurt bij het opnieuw starten (zie transfer.py).

    python -m spotapp.supervise [opties voor python -m spotapp]

- SIGTERM en SIGINT (docker stop, Ctrl+C) gaan door naar de app, die dan netjes stopt: het ophalen, de indexer
  en de databases. Daarna stopt de opstarter ook, met dezelfde code.
- Code 75 (bijwerken, database importeren): meteen opnieuw starten, met SPOTAPP_RESTART=1 zodat de app weet dat
  iets hem opnieuw start (anders biedt hij importeren niet aan).
- Start de app steeds meteen weer mis (binnen een paar seconden na een herstart), dan stopt de opstarter, zodat
  Docker (restart: unless-stopped) het overneemt in plaats van een snelle lus.
- Als proces 1 in een container ruimt hij ook processen op die zonder ouder achterblijven (zoals tini dat doet).
  Daarom geen tini in het image: dat zou bij elke build een Debian-pakket van dat moment ophalen.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

RESTART_CODE = 75   # zie update.RESTART_CODE (niet geïmporteerd: de opstarter laadt de app zelf niet)
MAX_QUICK = 5       # zoveel herstarts kort na elkaar, dan stoppen
QUICK = 10.0        # seconden


def exit_code(code: int) -> int:
    """Zoals een shell: gestopt door signaal N wordt 128 + N."""
    return 128 - code if code < 0 else code


def _wait(child: subprocess.Popen) -> int:
    """Wachten tot de app stopt. Als proces 1 ook elk ander kindproces opruimen dat stopt (anders blijft het als
    'zombie' hangen); signalen onderbreken het wachten niet (PEP 475)."""
    if os.getpid() != 1:
        return child.wait()
    while True:
        try:
            pid, status = os.waitpid(-1, 0)
        except ChildProcessError:
            return child.wait()
        if pid == child.pid:
            child.returncode = os.waitstatus_to_exitcode(status)
            return child.returncode


def run(args: list[str], command: list[str] | None = None) -> int:
    cmd = command or [sys.executable, "-m", "spotapp", "--no-browser", *args]
    env = {**os.environ, "SPOTAPP_RESTART": "1"}
    state = {"child": None, "stopping": False}

    def forward(signum, _frame):
        state["stopping"] = True
        child = state["child"]
        if child is not None and child.returncode is None:
            try:
                child.send_signal(signum)
            except ProcessLookupError:
                pass

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, forward)
    quick = 0
    while True:
        started = time.monotonic()
        state["child"] = subprocess.Popen(cmd, env=env)
        if state["stopping"]:  # het stopsignaal kwam net tijdens het starten
            state["child"].send_signal(signal.SIGTERM)
        code = _wait(state["child"])
        if state["stopping"]:  # gestopt op ons verzoek (uvicorn stopt netjes en geeft het signaal daarna door)
            return 0 if code in (0, -signal.SIGTERM, -signal.SIGINT) else exit_code(code)
        if code != RESTART_CODE:
            return exit_code(code)
        quick = quick + 1 if time.monotonic() - started < QUICK else 0
        if quick >= MAX_QUICK:
            print("Spotvervanger start steeds opnieuw; de opstarter stopt.", file=sys.stderr, flush=True)
            return 1
        print("Spotvervanger start opnieuw…", flush=True)


def main() -> int:
    return run(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
