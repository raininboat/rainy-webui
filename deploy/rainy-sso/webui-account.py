"""Read the existing single account and verify signing-key rotation compatibility."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys


DATABASE = Path('/home/rainy/.local/state/research-webui/panel/webui.db')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=('account', 'check', 'snapshot'))
    args = parser.parse_args()
    with sqlite3.connect(DATABASE.as_uri() + '?mode=ro', uri=True) as db:
        if args.operation == 'snapshot':
            with sqlite3.connect(':memory:') as backup:
                db.backup(backup)
                sys.stdout.buffer.write(backup.serialize())
            return
        accounts = db.execute('SELECT email FROM "user" LIMIT 2').fetchall()
        if len(accounts) != 1:
            raise SystemExit('Open WebUI must have exactly one existing account.')
        email = accounts[0][0]
        if not isinstance(email, str) or '@' not in email or any(not 33 <= ord(char) <= 126 for char in email):
            raise SystemExit('The existing account email is invalid.')
        if db.execute('SELECT EXISTS (SELECT 1 FROM app)').fetchone()[0]:
            raise SystemExit('Existing Open WebUI apps need separate signing-key rotation.')
        machine = db.execute("SELECT value FROM config WHERE key='machines.secrets'").fetchone()
        if machine and json.loads(machine[0]):
            raise SystemExit('Existing encrypted WebUI machine keys need separate migration.')
        # The installed WebUI derives encrypted valves directly from the signing key.
        if any(
            db.execute('SELECT EXISTS (SELECT 1 FROM ' + table + ')').fetchone()[0] for table in ('function', 'tool')
        ):
            raise SystemExit('Existing WebUI functions or tools need their valve encryption checked before rotation.')
        if args.operation == 'account':
            print(email)


if __name__ == '__main__':
    main()
