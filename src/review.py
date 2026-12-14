#!/usr/bin/env python3
"""access-review: compare an HR list with an access list and flag risks.

Run from the repo root:
    python3 src/review.py --as-of 2026-12-11

Exit codes (so it can run in automation):
    0  the review ran and nothing at or above --fail-on (default: high) was found
    1  the review ran and findings at or above --fail-on exist
    2  the review did not run: bad input data, bad config, or bad arguments

All data in this repo is synthetic. This is a learning project, not
production software.
"""
import argparse
import csv
import json
import sys
from collections import Counter, namedtuple
from datetime import date, datetime
from pathlib import Path

EXIT_OK, EXIT_FINDINGS, EXIT_ERROR = 0, 1, 2

SEVERITY_ORDER = {"High": 0, "Medium": 1, "Low": 2}

# Built-in policy. Override it with a JSON file (see config.json and --config).
DEFAULT_CONFIG = {
    "dormant_days": 90,                              # no login for more than this many days
    "privileged_departments": ["IT", "Security"],    # who may legitimately hold admin rights
}

USER_COLUMNS = {"employee_id", "name", "department", "status", "end_date", "business_group"}
ACCESS_COLUMNS = {"account", "employee_id", "system", "role", "privileged",
                  "last_login", "system_group"}

# Fields that must not be blank. (access.employee_id may be blank: that is an orphan.)
USER_REQUIRED = ("employee_id", "name", "department", "status", "business_group")
ACCESS_REQUIRED = ("account", "system", "role", "privileged", "system_group")

STATUSES = ("active", "leaver", "moved")
USER_GROUPS = ("A", "B")
SYSTEM_GROUPS = ("A", "B", "shared")
YES_NO = ("yes", "no")

ROW_KEY = "_row"       # physical line number in the CSV file (header is line 1)
EXTRA_KEY = "_extra"   # values found beyond the last header column

# level is "error" (the review cannot be trusted) or "warning" (one value is ignored)
Issue = namedtuple("Issue", "level source row message")


# ---------- config ----------
def default_config():
    return {"dormant_days": DEFAULT_CONFIG["dormant_days"],
            "privileged_departments": list(DEFAULT_CONFIG["privileged_departments"])}


def load_config(path=None):
    """Return the policy: built-in defaults, overridden by a JSON file if given."""
    config = default_config()
    if path is None:
        return config
    with open(path, encoding="utf-8-sig") as f:
        try:
            data = json.load(f)
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}: not valid JSON ({e})") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object like {{\"dormant_days\": 90}}")
    unknown = sorted(set(data) - set(DEFAULT_CONFIG))
    if unknown:
        raise ValueError(f"{path}: unknown setting(s): {', '.join(unknown)} "
                         f"(allowed: {', '.join(sorted(DEFAULT_CONFIG))})")
    config.update(data)

    days = config["dormant_days"]
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise ValueError(f"{path}: dormant_days must be a whole number, 1 or more")
    depts = config["privileged_departments"]
    if not isinstance(depts, list) or not all(isinstance(d, str) and d.strip() for d in depts):
        raise ValueError(f"{path}: privileged_departments must be a list of department names")
    config["privileged_departments"] = [d.strip() for d in depts]
    return config


# ---------- loading ----------
def load_csv(path, required):
    """Read a CSV into a list of dicts.

    Strips whitespace, accepts a UTF-8 BOM (Excel adds one), checks the required
    columns exist, and records each row's line number under ROW_KEY.
    """
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f, restkey=EXTRA_KEY)
        reader.fieldnames = [h.strip() for h in (reader.fieldnames or [])]
        missing = required - set(reader.fieldnames)
        if missing:
            raise ValueError(f"{path}: missing column(s): {', '.join(sorted(missing))}")
        rows = []
        for raw in reader:
            row = {}
            for key, value in raw.items():
                if key == EXTRA_KEY:
                    extra = [x.strip() for x in value if x.strip()]
                    if extra:
                        row[EXTRA_KEY] = ", ".join(extra)
                else:
                    row[key] = (value or "").strip()
            row[ROW_KEY] = reader.line_num
            rows.append(row)
        return rows


def load_users(path):
    """Load the HR list and normalise case (Leaver -> leaver, b -> B)."""
    rows = load_csv(path, USER_COLUMNS)
    for r in rows:
        r["status"] = r["status"].lower()
        r["business_group"] = r["business_group"].upper()
    return rows


def load_access(path):
    """Load the access list and normalise case (YES -> yes, SHARED -> shared)."""
    rows = load_csv(path, ACCESS_COLUMNS)
    for r in rows:
        r["privileged"] = r["privileged"].lower()
        group = r["system_group"]
        r["system_group"] = "shared" if group.lower() == "shared" else group.upper()
    return rows


def parse_date(text):
    """Return a date, or None if the field is empty. Raises ValueError if unreadable."""
    return datetime.strptime(text, "%Y-%m-%d").date() if text else None


def safe_date(text):
    """Like parse_date, but returns None for an unreadable date instead of crashing."""
    try:
        return parse_date(text)
    except ValueError:
        return None


def index_users(users):
    return {u["employee_id"]: u for u in users}


# ---------- validation ----------
def _issue(level, source, row, ident, message):
    return Issue(level, source, row, f"{ident}: {message}" if ident else message)


def validate_users(users, source="users.csv"):
    """Check the HR list. Returns a list of Issue (errors and warnings)."""
    if not users:
        return [Issue("error", source, 1,
                      "no data rows: every account would be reported as an orphan")]
    issues, first_seen = [], {}
    for i, u in enumerate(users):
        row = u.get(ROW_KEY, i + 2)
        eid = u.get("employee_id", "")
        ident = eid or "(no employee_id)"

        if u.get(EXTRA_KEY):
            issues.append(_issue("error", source, row, ident,
                                 f"more values than header columns (extra: {u[EXTRA_KEY]})"))
        missing = [f for f in USER_REQUIRED if not u.get(f)]
        if missing:
            issues.append(_issue("error", source, row, ident,
                                 f"missing required field(s): {', '.join(missing)}"))
        if eid:
            if eid in first_seen:
                issues.append(_issue("error", source, row, ident,
                                     f"duplicate employee_id (first seen on row {first_seen[eid]})"))
            else:
                first_seen[eid] = row
        status = u.get("status", "")
        if status and status not in STATUSES:
            issues.append(_issue("error", source, row, ident,
                                 f"status '{status}' must be one of: {', '.join(STATUSES)}"))
        group = u.get("business_group", "")
        if group and group not in USER_GROUPS:
            issues.append(_issue("error", source, row, ident,
                                 f"business_group '{group}' must be one of: {', '.join(USER_GROUPS)}"))
        end = u.get("end_date", "")
        if end and safe_date(end) is None:
            issues.append(_issue("warning", source, row, ident,
                                 f"unreadable end_date '{end}' (expected YYYY-MM-DD), ignored"))
        elif not end and status in ("leaver", "moved"):
            issues.append(_issue("warning", source, row, ident,
                                 f"status is '{status}' but end_date is blank"))
    return issues


def validate_access(access, source="access.csv"):
    """Check the access list. Returns a list of Issue (errors and warnings)."""
    if not access:
        return [Issue("warning", source, 1, "no data rows: nothing to review")]
    issues, first_seen = [], {}
    for i, a in enumerate(access):
        row = a.get(ROW_KEY, i + 2)
        acct = a.get("account", "")
        ident = acct or "(no account)"

        if a.get(EXTRA_KEY):
            issues.append(_issue("error", source, row, ident,
                                 f"more values than header columns (extra: {a[EXTRA_KEY]})"))
        missing = [f for f in ACCESS_REQUIRED if not a.get(f)]
        if missing:
            issues.append(_issue("error", source, row, ident,
                                 f"missing required field(s): {', '.join(missing)}"))
        if acct:
            if acct in first_seen:
                issues.append(_issue("error", source, row, ident,
                                     f"duplicate account (first seen on row {first_seen[acct]})"))
            else:
                first_seen[acct] = row
        priv = a.get("privileged", "")
        if priv and priv not in YES_NO:
            issues.append(_issue("error", source, row, ident,
                                 f"privileged '{priv}' must be yes or no"))
        group = a.get("system_group", "")
        if group and group not in SYSTEM_GROUPS:
            issues.append(_issue("error", source, row, ident,
                                 f"system_group '{group}' must be one of: {', '.join(SYSTEM_GROUPS)}"))
        login = a.get("last_login", "")
        if login and safe_date(login) is None:
            issues.append(_issue("warning", source, row, ident,
                                 f"unreadable last_login '{login}' (expected YYYY-MM-DD), "
                                 "dormant check skipped for this row"))
    return issues


def validate(users, access, users_source="users.csv", access_source="access.csv"):
    return validate_users(users, users_source) + validate_access(access, access_source)


def format_issue(issue):
    return f"{issue.level}: {issue.source} row {issue.row}: {issue.message}"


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


def check_privileged(users, access, config=None):
    """Medium/High: admin rights held outside the privileged departments.

    High if the person has moved (rights probably left over from an old role),
    Medium otherwise. Leavers and orphans are covered by their own checks.
    """
    allowed = {d.lower() for d in (config or DEFAULT_CONFIG)["privileged_departments"]}
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if not u or row["privileged"].lower() != "yes":
            continue
        if u["status"] == "leaver" or u["department"].lower() in allowed:
            continue
        sev = "High" if u["status"] == "moved" else "Medium"
        why = ("moved role, admin rights likely left over" if sev == "High"
               else "department is not approved for admin rights")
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


def check_dormant(users, access, as_of, config=None):
    """Low: no login for more than dormant_days days (or never logged in)."""
    limit = (config or DEFAULT_CONFIG)["dormant_days"]
    out = []
    for row in access:
        login = safe_date(row["last_login"])
        if login is None and row["last_login"]:
            continue  # unreadable date: already warned about, cannot judge dormancy
        if login is None:
            out.append((row["account"], "dormant_account", "Low",
                        f"No login recorded for {row['system']}"))
        elif (as_of - login).days > limit:
            out.append((row["account"], "dormant_account", "Low",
                        f"No login for {(as_of - login).days} days on {row['system']} (last {login})"))
    return out


def run_checks(users, access, as_of, config=None):
    findings = (check_leaver_active(users, access)
                + check_orphan(users, access)
                + check_privileged(users, access, config)
                + check_cross_group(users, access)
                + check_dormant(users, access, as_of, config))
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


def exit_code_for(findings, fail_on):
    """EXIT_FINDINGS if any finding is at or above the fail_on severity, else EXIT_OK."""
    if fail_on == "never":
        return EXIT_OK
    limit = SEVERITY_ORDER[fail_on.capitalize()]
    return EXIT_FINDINGS if any(SEVERITY_ORDER[f[2]] <= limit for f in findings) else EXIT_OK


# ---------- command line ----------
def date_arg(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        raise argparse.ArgumentTypeError(f"'{text}' is not a valid date (use YYYY-MM-DD)") from None


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Compare an HR list with an access list and flag risks.",
        epilog=("exit codes:\n"
                "  0  review ran; nothing at or above --fail-on\n"
                "  1  review ran; findings at or above --fail-on exist\n"
                "  2  review did not run (bad input, config or arguments)"),
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--users", default="data/users.csv", help="HR list (default: data/users.csv)")
    p.add_argument("--access", default="data/access.csv", help="access list (default: data/access.csv)")
    p.add_argument("--output", default="findings.csv", help="where to write findings (default: findings.csv)")
    p.add_argument("--config", default=None,
                   help="policy file, JSON (default: config.json if it exists, else built-in policy)")
    p.add_argument("--as-of", type=date_arg, default=date.today(),
                   help="review date, YYYY-MM-DD (default: today)")
    p.add_argument("--fail-on", choices=["high", "medium", "low", "never"], default="high",
                   help="exit 1 if findings at or above this severity exist (default: high)")
    p.add_argument("--strict", action="store_true",
                   help="treat input warnings (such as bad dates) as errors")
    args = p.parse_args(argv)

    try:
        config_path = args.config or ("config.json" if Path("config.json").is_file() else None)
        config = load_config(config_path)
        users = load_users(args.users)
        access = load_access(args.access)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR

    issues = validate(users, access, args.users, args.access)
    for issue in issues:
        print(format_issue(issue), file=sys.stderr)
    errors = [i for i in issues if i.level == "error"]
    warnings = [i for i in issues if i.level == "warning"]
    if errors or (args.strict and warnings):
        blocking = len(errors) + (len(warnings) if args.strict else 0)
        print(f"Review not run: {blocking} input problem(s) must be fixed first.", file=sys.stderr)
        return EXIT_ERROR

    findings = run_checks(users, access, args.as_of, config)
    write_findings(findings, args.output)
    print(summary_line(findings))
    print(f"Details written to {args.output}")
    if warnings:
        print(f"Note: {len(warnings)} input warning(s) (see above)")

    code = exit_code_for(findings, args.fail_on)
    if code == EXIT_FINDINGS:
        print(f"Exiting with code 1: findings at or above '{args.fail_on}' severity exist "
              "(use --fail-on never to disable).", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
