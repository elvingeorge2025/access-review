#!/usr/bin/env python3
"""access-review: compare an HR list with an access list and flag risks.

Run from the repo root:
    python3 src/review.py --users data/users.csv --access data/access.csv

All data in this repo is synthetic. This is a learning project, not
production software.
"""
import argparse
import csv
import sys
from collections import Counter
from datetime import date, datetime

SEVERITY_ORDER = {"High": 0, "Medium": 1, "Low": 2}
PRIVILEGED_DEPARTMENTS = {"IT", "Security"}   # who may legitimately hold admin rights
DORMANT_DAYS = 90

USER_COLUMNS = {"employee_id", "name", "department", "status", "end_date", "business_group"}
ACCESS_COLUMNS = {"account", "employee_id", "system", "role", "privileged",
                  "last_login", "system_group"}


# ---------- loading ----------
def load_csv(path, required):
    """Read a CSV into a list of dicts, stripping whitespace, checking columns."""
    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing column(s): {', '.join(sorted(missing))}")
        return [{k: (v or "").strip() for k, v in row.items()} for row in reader]


def parse_date(text):
    """Return a date, or None if the field is empty."""
    return datetime.strptime(text, "%Y-%m-%d").date() if text else None


def safe_date(text):
    """Like parse_date, but returns None for an unreadable date instead of crashing."""
    try:
        return parse_date(text)
    except ValueError:
        return None


def warn_bad_dates(users, access):
    """Print one warning per unreadable date (to stderr) and return how many there were.

    Row numbers count the header as row 1, so the first data row is row 2.
    The checks tolerate bad dates: a bad end_date is ignored, and a row with a
    bad last_login is skipped by the dormant check only (the other four checks
    still run on it, so a leaver is never missed because of a typo).
    """
    bad = 0
    for n, u in enumerate(users, start=2):
        if u["end_date"] and safe_date(u["end_date"]) is None:
            print(f"warning: users row {n} ({u['employee_id']}): unreadable end_date "
                  f"'{u['end_date']}', ignored", file=sys.stderr)
            bad += 1
    for n, row in enumerate(access, start=2):
        if row["last_login"] and safe_date(row["last_login"]) is None:
            print(f"warning: access row {n} ({row['account']}): unreadable last_login "
                  f"'{row['last_login']}', dormant check skipped for this row", file=sys.stderr)
            bad += 1
    return bad


def index_users(users):
    return {u["employee_id"]: u for u in users}


# ---------- the five checks ----------
# Each check returns a list of findings: (account, check, severity, reason)

def check_leaver_active(users, access):
    """High: HR says the person left, but the account still exists."""
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if u and u["status"] == "leaver":
            reason = f"{u['name']} left on {u['end_date'] or 'unknown date'} but still has {row['role']} access to {row['system']}"
            end, login = safe_date(u["end_date"]), safe_date(row["last_login"])
            if end and login and login > end:
                reason += f" (logged in {login} after leaving)"
            out.append((row["account"], "leaver_active", "High", reason))
    return out


def check_orphan(users, access):
    """High: the account's employee ID is blank or not in the HR list."""
    known = set(index_users(users))
    return [
        (row["account"], "orphan_account", "High",
         f"No matching employee for ID '{row['employee_id'] or '(blank)'}' on {row['system']}")
        for row in access if row["employee_id"] not in known
    ]


def check_privileged(users, access):
    """Medium/High: admin rights held outside IT or Security.

    High if the person has moved (rights probably left over from an old role),
    Medium otherwise. Leavers and orphans are covered by their own checks.
    """
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if not u or row["privileged"].lower() != "yes":
            continue
        if u["status"] == "leaver" or u["department"] in PRIVILEGED_DEPARTMENTS:
            continue
        sev = "High" if u["status"] == "moved" else "Medium"
        why = "moved role, admin rights likely left over" if sev == "High" else "not an IT/Security role"
        out.append((row["account"], "privileged_wrong_person", sev,
                    f"{u['name']} ({u['department']}) holds privileged {row['role']} on {row['system']}: {why}"))
    return out


def check_cross_group(users, access):
    """Medium: a group A user on a group B-only system, or the reverse."""
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if not u:
            continue
        ug, sg = u["business_group"], row["system_group"]
        if sg in ("A", "B") and ug in ("A", "B") and ug != sg:
            out.append((row["account"], "cross_group_access", "Medium",
                        f"{u['name']} is in group {ug} but can use {row['system']} (group {sg} only)"))
    return out


def check_dormant(users, access, as_of):
    """Low: no login for more than DORMANT_DAYS days (or never logged in)."""
    out = []
    for row in access:
        login = safe_date(row["last_login"])
        if login is None and row["last_login"]:
            continue  # unreadable date: already warned about, cannot judge dormancy
        if login is None:
            out.append((row["account"], "dormant_account", "Low",
                        f"No login recorded for {row['system']}"))
        elif (as_of - login).days > DORMANT_DAYS:
            out.append((row["account"], "dormant_account", "Low",
                        f"No login for {(as_of - login).days} days on {row['system']} (last {login})"))
    return out


def run_checks(users, access, as_of):
    findings = (check_leaver_active(users, access)
                + check_orphan(users, access)
                + check_privileged(users, access)
                + check_cross_group(users, access)
                + check_dormant(users, access, as_of))
    # High first, then by account name, so output is stable.
    return sorted(findings, key=lambda f: (SEVERITY_ORDER[f[2]], f[0], f[1]))


# ---------- output ----------
def write_findings(findings, path):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["account", "check", "severity", "reason"])
        w.writerows(findings)


def summary_line(findings):
    counts = Counter(f[2] for f in findings)
    n = len(findings)
    word = "finding" if n == 1 else "findings"
    return f"{n} {word}: {counts['High']} High, {counts['Medium']} Medium, {counts['Low']} Low"


# ---------- command line ----------
def main(argv=None):
    p = argparse.ArgumentParser(description="Compare an HR list with an access list and flag risks.")
    p.add_argument("--users", default="data/users.csv", help="HR list (default: data/users.csv)")
    p.add_argument("--access", default="data/access.csv", help="access list (default: data/access.csv)")
    p.add_argument("--output", default="findings.csv", help="where to write findings (default: findings.csv)")
    p.add_argument("--as-of", type=parse_date, default=date.today(),
                   help="review date, YYYY-MM-DD (default: today)")
    args = p.parse_args(argv)

    try:
        users = load_csv(args.users, USER_COLUMNS)
        access = load_csv(args.access, ACCESS_COLUMNS)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    bad_dates = warn_bad_dates(users, access)
    findings = run_checks(users, access, args.as_of)
    write_findings(findings, args.output)
    print(summary_line(findings))
    print(f"Details written to {args.output}")
    if bad_dates:
        print(f"Note: {bad_dates} unreadable date(s) were ignored (see warnings above)")
    return 0


if __name__ == "__main__":
    sys.exit(main())