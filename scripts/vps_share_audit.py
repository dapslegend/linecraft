#!/usr/bin/env python3
"""Read Sporty share codes from a remote VPS (fresh IP) and import them.

Sporty throttles a single IP after a burst of share lookups (HTTP 403). If the
local machine is blocked, run the lookup from a remote box instead:

    set VPS_HOST=1.2.3.4  VPS_USER=root  VPS_PASS=...  (never commit these)
    python scripts/vps_share_audit.py CODE1 CODE2 ...
    python scripts/vps_share_audit.py --ledger --import

Credentials are read from the environment only. Nothing is written to the repo
except the reconstructed legs (--import), and nothing is staked.
"""

from __future__ import annotations

import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "src"))

from share_lookup import ledger_codes, parse_share, print_ticket, summarise, write_ledger  # noqa: E402

REMOTE = r'''
import json, ssl, sys, time, urllib.request, urllib.error
ORIGIN = "https://www.sportybet.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
codes = json.loads(sys.argv[1])
ctx = ssl.create_default_context()
out = {}
for code in codes:
    url = ORIGIN + "/api/ng/orders/share/" + code.upper()
    payload = None
    for attempt in range(4):
        req = urllib.request.Request(url, headers={
            "User-Agent": UA, "Accept": "application/json",
            "Current-Country": "NG", "Origin": ORIGIN,
            "Referer": ORIGIN + "/ng/",
        })
        try:
            with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
                payload = json.loads(r.read().decode())
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                payload = {"error": "not found"}
                break
            time.sleep(4 * (attempt + 1))
        except Exception as e:
            payload = {"error": str(e)[:120]}
            time.sleep(3 * (attempt + 1))
    out[code] = payload
    time.sleep(1.5)
print(json.dumps(out))
'''


def remote_fetch(codes: list[str]) -> dict[str, Any]:
    import paramiko

    host = os.environ.get("VPS_HOST", "")
    user = os.environ.get("VPS_USER", "root")
    password = os.environ.get("VPS_PASS", "")
    port = int(os.environ.get("VPS_PORT", "22"))
    if not host or not password:
        raise SystemExit("set VPS_HOST and VPS_PASS in the environment")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, port=port, username=user, password=password, timeout=25)
    try:
        # Stage the helper and the code list under /tmp on the remote box.
        script_path = "/tmp/linecraft_share_remote.py"
        codes_path = "/tmp/linecraft_codes.json"
        sftp = client.open_sftp()
        with sftp.open(script_path, "w") as fh:
            fh.write(REMOTE)
        with sftp.open(codes_path, "w") as fh:
            fh.write(json.dumps(codes))
        sftp.close()
        cmd = f"python3 {script_path} \"$(cat {codes_path})\""
        _stdin, stdout, stderr = client.exec_command(cmd, timeout=900)
        raw = stdout.read().decode()
        err = stderr.read().decode()
        if not raw.strip():
            raise SystemExit(f"remote produced no output: {err[:400]}")
        return json.loads(raw)
    finally:
        client.close()


def main(argv: list[str]) -> int:
    codes = [a for a in argv if not a.startswith("-")]
    if "--ledger" in argv:
        codes = ledger_codes() + codes
    codes = list(dict.fromkeys(c.strip().upper() for c in codes if c.strip()))
    if not codes:
        print(__doc__)
        return 2

    raw = remote_fetch(codes)
    tickets = []
    for code in codes:
        payload = raw.get(code)
        if not isinstance(payload, dict) or str(payload.get("bizCode")) != "10000":
            err = (payload or {}).get("error") or (payload or {}).get("message") or "no payload"
            print(f"{code}: {err}")
            continue
        ticket = summarise(parse_share(payload))
        tickets.append(ticket)
        print_ticket(ticket)

    if "--import" in argv and tickets:
        write_ledger(tickets)
        print(f"imported {len(tickets)} tickets into tickets.json")
    if tickets:
        won = sum(1 for t in tickets if t["state"] == "WON")
        lost = sum(1 for t in tickets if t["state"] == "LOST")
        open_ = sum(1 for t in tickets if t["state"] == "OPEN")
        wins = sum(t["tally"].get("win", 0) for t in tickets)
        losses = sum(t["tally"].get("loss", 0) for t in tickets)
        print(f"\n{len(tickets)} tickets: {won} won, {lost} lost, {open_} open")
        print(f"settled legs: {wins} won, {losses} lost ({wins / max(1, wins + losses):.1%})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
