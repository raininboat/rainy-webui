"""Scan outgoing Git history for ignored data paths and obvious credentials."""

import argparse
import re
import subprocess


CREDENTIAL = re.compile(
    rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----'
    rb'|\bgh[pousr]_[A-Za-z0-9_]{30,}'
    rb'|\bgithub_pat_[A-Za-z0-9_]{30,}'
    rb'|\bsk-(?:proj-|svcacct-)[A-Za-z0-9_-]{28,}'
    rb'|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b'
)


def git(*args):
    return subprocess.check_output(['git', *args])


def inspect(base, tip):
    checked = set()
    findings = set()
    for commit in git('rev-list', f'{base}..{tip}').decode().splitlines():
        changed = git(
            'diff-tree',
            '--no-commit-id',
            '-m',
            '-r',
            '--name-only',
            '--diff-filter=ACMRT',
            '-z',
            commit,
        )
        if not changed:
            continue
        ignored = subprocess.run(
            ['git', 'check-ignore', '--no-index', '--stdin', '-z'],
            input=changed,
            stdout=subprocess.PIPE,
        )
        if ignored.returncode not in (0, 1):
            raise subprocess.CalledProcessError(ignored.returncode, ignored.args)
        for path in set(ignored.stdout.split(b'\0')) - {b''}:
            findings.add((commit, path.decode(errors='backslashreplace'), 'ignored data path'))
        for raw_path in set(changed.split(b'\0')) - {b''}:
            path = raw_path.decode(errors='surrogateescape')
            # A merge can report paths from both parents even if absent in its result.
            lookup = subprocess.run(
                ['git', 'rev-parse', '--verify', '--quiet', f'{commit}:{path}'],
                stdout=subprocess.PIPE,
                check=False,
            )
            if lookup.returncode:
                continue
            blob = lookup.stdout.decode().strip()
            if blob in checked:
                continue
            checked.add(blob)
            if git('cat-file', '-t', blob).strip() == b'blob' and CREDENTIAL.search(git('cat-file', 'blob', blob)):
                findings.add((commit, path, 'possible credential'))
    for commit, path, reason in sorted(findings):
        print(f'{commit[:12]} {reason}: {path!r}')
    if findings:
        return 1
    print(f'Privacy preflight passed for {len(checked)} changed Git objects.')
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('base', help='Known public ancestor or destination commit')
    parser.add_argument('tip', nargs='?', default='HEAD')
    args = parser.parse_args()
    # Resolve user input to commit IDs before passing it to Git revision syntax.
    base, tip = (
        git('rev-parse', '--verify', '--end-of-options', ref + '^{commit}').decode().strip()
        for ref in (args.base, args.tip)
    )
    return inspect(base, tip)


if __name__ == '__main__':
    raise SystemExit(main())
