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
import copy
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
    "disabled_retention_days": 90,                   # a leaver's disabled account may exist this long
    "privileged_departments": ["IT", "Security"],    # who may legitimately hold admin rights
    # Role pairs one person must not hold together (segregation of duties).
    "sod_rules": [
        {"name": "request_and_approve", "roles": ["requester", "approver"],
         "same_system": True, "severity": "High"},
        {"name": "admin_and_approve", "roles": ["admin", "approver"],
         "same_system": True, "severity": "High"},
        {"name": "edit_and_approve", "roles": ["editor", "approver"],
         "same_system": True, "severity": "Medium"},
    ],
}

SOD_RULE_KEYS = {"name", "roles", "same_system", "severity"}

USER_COLUMNS = {"employee_id", "name", "department", "status", "end_date", "business_group"}
ACCESS_COLUMNS = {"account", "employee_id", "system", "role", "privileged",
                  "last_login", "system_group"}

# Fields that must not be blank. (access.employee_id may be blank: that is an orphan.)
SERVICE_COLUMNS = {"account", "owner_employee_id", "purpose"}
SERVICE_REQUIRED = ("account", "owner_employee_id", "purpose")
EXCEPTION_COLUMNS = {"account", "check", "reason", "approved_by", "expires"}
EXCEPTION_REQUIRED = ("account", "check", "reason", "approved_by", "expires")
# Every check name a finding can have. An exception for any other name is an error.
KNOWN_CHECKS = ("leaver_active", "leaver_disabled_cleanup", "orphan_account",
                "service_account_owner", "privileged_wrong_person", "sod_conflict",
                "cross_group_access", "dormant_account")
USER_REQUIRED = ("employee_id", "name", "department", "status", "business_group")
ACCESS_REQUIRED = ("account", "system", "role", "privileged", "system_group")

STATUSES = ("active", "leaver", "moved")
USER_GROUPS = ("A", "B")
SYSTEM_GROUPS = ("A", "B", "shared")
YES_NO = ("yes", "no")
ACCOUNT_STATUSES = ("enabled", "disabled")

ROW_KEY = "_row"       # physical line number in the CSV file (header is line 1)
EXTRA_KEY = "_extra"   # values found beyond the last header column

# level is "error" (the review cannot be trusted) or "warning" (one value is ignored)
Issue = namedtuple("Issue", "level source row message")


# ---------- config ----------
def default_config():
    return copy.deepcopy(DEFAULT_CONFIG)


def _clean_sod_rules(rules, path):
    """Validate the segregation-of-duties rules and return them in a standard form."""
    if not isinstance(rules, list):
        raise ValueError(f"{path}: sod_rules must be a list of rules")
    cleaned, names = [], set()
    for i, rule in enumerate(rules, start=1):
        where = f"{path}: sod_rules[{i}]"
        if not isinstance(rule, dict):
            raise ValueError(f"{where} must be an object like {{\"name\": ..., \"roles\": [...]}}")
        unknown = sorted(set(rule) - SOD_RULE_KEYS)
        if unknown:
            raise ValueError(f"{where}: unknown field(s): {', '.join(unknown)} "
                             f"(allowed: {', '.join(sorted(SOD_RULE_KEYS))})")
        name = rule.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{where}: name must be a non-empty text")
        if name.strip() in names:
            raise ValueError(f"{where}: duplicate rule name '{name.strip()}'")
        names.add(name.strip())
        roles = rule.get("roles")
        if not isinstance(roles, list) or not all(isinstance(r, str) and r.strip() for r in roles):
            raise ValueError(f"{where}: roles must be a list of role names")
        roles = [r.strip().lower() for r in roles]
        if len(roles) < 2 or len(set(roles)) != len(roles):
            raise ValueError(f"{where}: roles must list at least two different roles")
        same_system = rule.get("same_system", True)
        if not isinstance(same_system, bool):
            raise ValueError(f"{where}: same_system must be true or false")
        severity = rule.get("severity", "Medium")
        if not isinstance(severity, str) or severity.strip().capitalize() not in SEVERITY_ORDER:
            raise ValueError(f"{where}: severity must be High, Medium or Low")
        cleaned.append({"name": name.strip(), "roles": roles, "same_system": same_system,
                        "severity": severity.strip().capitalize()})
    return cleaned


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
    keep = config["disabled_retention_days"]
    if isinstance(keep, bool) or not isinstance(keep, int) or keep < 0:
        raise ValueError(f"{path}: disabled_retention_days must be a whole number, 0 or more")
    depts = config["privileged_departments"]
    if not isinstance(depts, list) or not all(isinstance(d, str) and d.strip() for d in depts):
        raise ValueError(f"{path}: privileged_departments must be a list of department names")
    config["privileged_departments"] = [d.strip() for d in depts]
    config["sod_rules"] = _clean_sod_rules(config["sod_rules"], path)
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
    """Load the access list and normalise case (YES -> yes, SHARED -> shared).

    The account_status column is optional: if it is missing or blank, the
    account counts as enabled.
    """
    rows = load_csv(path, ACCESS_COLUMNS)
    for r in rows:
        r["privileged"] = r["privileged"].lower()
        r["account_status"] = r.get("account_status", "").lower() or "enabled"
        group = r["system_group"]
        r["system_group"] = "shared" if group.lower() == "shared" else group.upper()
    return rows


def load_service_accounts(path):
    """Load the service-account inventory (account, owner_employee_id, purpose)."""
    return load_csv(path, SERVICE_COLUMNS)


def load_exceptions(path):
    """Load approved exceptions. Check names are matched in lower case."""
    rows = load_csv(path, EXCEPTION_COLUMNS)
    for r in rows:
        r["check"] = r["check"].lower()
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


def setting(config, key):
    """Read one policy setting, falling back to the built-in default."""
    return (config or {}).get(key, DEFAULT_CONFIG[key])


def is_enabled(row):
    """An access row with no account_status (or a blank one) counts as enabled."""
    return row.get("account_status", "enabled") != "disabled"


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
        status = a.get("account_status", "")
        if status and status not in ACCOUNT_STATUSES:
            issues.append(_issue("error", source, row, ident,
                                 f"account_status '{status}' must be one of: {', '.join(ACCOUNT_STATUSES)}"))
        login = a.get("last_login", "")
        if login and safe_date(login) is None:
            issues.append(_issue("warning", source, row, ident,
                                 f"unreadable last_login '{login}' (expected YYYY-MM-DD), "
                                 "dormant check skipped for this row"))
    return issues


def validate_service_accounts(service_accounts, access, source="service_accounts.csv"):
    """Check the service-account inventory. Returns a list of Issue."""
    issues, first_seen = [], {}
    in_access = {a["account"] for a in access}
    for i, s in enumerate(service_accounts):
        row = s.get(ROW_KEY, i + 2)
        acct = s.get("account", "")
        ident = acct or "(no account)"

        if s.get(EXTRA_KEY):
            issues.append(_issue("error", source, row, ident,
                                 f"more values than header columns (extra: {s[EXTRA_KEY]})"))
        missing = [f for f in SERVICE_REQUIRED if not s.get(f)]
        if missing:
            issues.append(_issue("error", source, row, ident,
                                 f"missing required field(s): {', '.join(missing)}"))
        if acct:
            if acct in first_seen:
                issues.append(_issue("error", source, row, ident,
                                     f"duplicate account (first seen on row {first_seen[acct]})"))
            else:
                first_seen[acct] = row
            if acct not in in_access:
                issues.append(_issue("warning", source, row, ident,
                                     "not found in the access list (stale inventory entry?)"))
    return issues


def validate_exceptions(exceptions, source="exceptions.csv"):
    """Check the exceptions file. Every problem here is an error.

    An exception that is unreadable could silently hide a finding for ever,
    so nothing is guessed: it must be fixed.
    """
    issues, first_seen = [], {}
    for i, e in enumerate(exceptions):
        row = e.get(ROW_KEY, i + 2)
        ident = f"{e.get('account') or '(no account)'} / {e.get('check') or '(no check)'}"

        if e.get(EXTRA_KEY):
            issues.append(_issue("error", source, row, ident,
                                 f"more values than header columns (extra: {e[EXTRA_KEY]})"))
        missing = [f for f in EXCEPTION_REQUIRED if not e.get(f)]
        if missing:
            issues.append(_issue("error", source, row, ident,
                                 f"missing required field(s): {', '.join(missing)}"))
        check = e.get("check", "")
        if check and check not in KNOWN_CHECKS:
            issues.append(_issue("error", source, row, ident,
                                 f"unknown check '{check}' (known: {', '.join(KNOWN_CHECKS)})"))
        expires = e.get("expires", "")
        if expires and safe_date(expires) is None:
            issues.append(_issue("error", source, row, ident,
                                 f"unreadable expires '{expires}' (expected YYYY-MM-DD); "
                                 "every exception needs a valid expiry date"))
        key = (e.get("account", ""), check)
        if key[0] and key[1]:
            if key in first_seen:
                issues.append(_issue("error", source, row, ident,
                                     f"duplicate exception (first seen on row {first_seen[key]})"))
            else:
                first_seen[key] = row
    return issues


def validate(users, access, users_source="users.csv", access_source="access.csv"):
    return validate_users(users, users_source) + validate_access(access, access_source)


def format_issue(issue):
    return f"{issue.level}: {issue.source} row {issue.row}: {issue.message}"


# ---------- the five checks ----------
# Each check returns a list of findings: (account, check, severity, reason)

def check_leaver_active(users, access):
    """High: HR says the person left, but the account is still enabled."""
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if u and u["status"] == "leaver" and is_enabled(row):
            reason = f"{u['name']} left on {u['end_date'] or 'unknown date'} but still has {row['role']} access to {row['system']}"
            end, login = safe_date(u["end_date"]), safe_date(row["last_login"])
            if end and login and login > end:
                reason += f" (logged in {login} after leaving)"
            out.append((row["account"], "leaver_active", "High", reason))
    return out


def check_disabled_leaver_cleanup(users, access, as_of, config=None):
    """Low: a leaver's account is disabled, but still exists after the retention period.

    Keeping a disabled account for a while is normal. It should be deleted
    once disabled_retention_days have passed since the person left.
    """
    keep = setting(config, "disabled_retention_days")
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if not u or u["status"] != "leaver" or is_enabled(row):
            continue
        end = safe_date(u["end_date"])
        if end is None:
            continue  # no usable end date, so we cannot judge how long it has been
        days = (as_of - end).days
        if days > keep:
            out.append((row["account"], "leaver_disabled_cleanup", "Low",
                        f"{u['name']}'s account on {row['system']} is disabled but still exists "
                        f"{days} days after leaving (retention limit {keep} days)"))
    return out


def check_orphan(users, access, service_accounts=None):
    """High: the account's employee ID is blank or not in the HR list.

    Accounts listed in the service-account inventory are not orphans: they
    have a named owner, which check_service_account_owners looks at instead.
    Low if the account is disabled: it cannot be used, but it still needs
    an owner or deleting.
    """
    known = set(index_users(users))
    listed = {s["account"] for s in service_accounts or []}
    out = []
    for row in access:
        if row["employee_id"] in known or row["account"] in listed:
            continue
        disabled = not is_enabled(row)
        reason = f"No matching employee for ID '{row['employee_id'] or '(blank)'}' on {row['system']}"
        if disabled:
            reason += " (account is disabled: delete it or assign an owner)"
        out.append((row["account"], "orphan_account", "Low" if disabled else "High", reason))
    return out


def check_service_account_owners(users, access, service_accounts):
    """High: a listed service account has no accountable owner (left, or not in HR)."""
    by_id = index_users(users)
    by_account = {row["account"]: row for row in access}
    out = []
    for s in service_accounts or []:
        row = by_account.get(s["account"])
        if row is None or not is_enabled(row):
            continue  # stale entries are reported by validation; disabled ones cannot be used
        owner = by_id.get(s["owner_employee_id"])
        if owner is None:
            out.append((s["account"], "service_account_owner", "High",
                        f"Owner '{s['owner_employee_id']}' of this service account ({s['purpose']}) "
                        "is not in the HR list"))
        elif owner["status"] == "leaver":
            out.append((s["account"], "service_account_owner", "High",
                        f"Owner {owner['name']} left on {owner['end_date'] or 'unknown date'}; "
                        f"nobody is accountable for this service account ({s['purpose']})"))
    return out


def check_privileged(users, access, config=None):
    """Medium/High: admin rights held outside the privileged departments.

    High if the person has moved (rights probably left over from an old role),
    Medium otherwise. Leavers and orphans are covered by their own checks.
    """
    allowed = {d.lower() for d in setting(config, "privileged_departments")}
    by_id = index_users(users)
    out = []
    for row in access:
        u = by_id.get(row["employee_id"])
        if not u or row["privileged"].lower() != "yes" or not is_enabled(row):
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
        if not u or not is_enabled(row):
            continue
        ug, sg = u["business_group"], row["system_group"]
        if sg in ("A", "B") and ug in ("A", "B") and ug != sg:
            out.append((row["account"], "cross_group_access", "Medium",
                        f"{u['name']} is in group {ug} but can use {row['system']} (group {sg} only)"))
    return out


def check_sod(users, access, config=None):
    """Segregation of duties: one person holds a conflicting set of roles.

    A person holds a role through a row in the access list. Only enabled
    accounts of people still at the company count (leavers and orphans have
    their own checks). The finding is reported on the first account involved
    (alphabetically); the reason names all of them.
    """
    rules = setting(config, "sod_rules")
    by_id = index_users(users)
    held = {}
    for row in access:
        u = by_id.get(row["employee_id"])
        if u and u["status"] != "leaver" and is_enabled(row):
            held.setdefault(row["employee_id"], []).append(row)
    out = []
    for emp, rows in held.items():
        name = by_id[emp]["name"]
        for rule in rules:
            if rule["same_system"]:
                by_system = {}
                for r in rows:
                    by_system.setdefault(r["system"], []).append(r)
                scopes = [(f"on {system}", rs) for system, rs in sorted(by_system.items())]
            else:
                scopes = [("across systems", rows)]
            for where, scope_rows in scopes:
                by_role = {}
                for r in scope_rows:
                    by_role.setdefault(r["role"].lower(), []).append(r["account"])
                if not set(rule["roles"]) <= set(by_role):
                    continue
                accounts = sorted(a for role in rule["roles"] for a in by_role[role])
                detail = " and ".join(f"{role} ({', '.join(sorted(by_role[role]))})"
                                      for role in rule["roles"])
                out.append((accounts[0], "sod_conflict", rule["severity"],
                            f"{name} holds conflicting roles {where}: {detail} [{rule['name']}]"))
    return out


def check_dormant(users, access, as_of, config=None):
    """Low: no login for more than dormant_days days (or never logged in)."""
    limit = setting(config, "dormant_days")
    out = []
    for row in access:
        if not is_enabled(row):
            continue  # a disabled account cannot be used, so "unused" is not a risk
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


def run_checks(users, access, as_of, config=None, service_accounts=None):
    findings = (check_leaver_active(users, access)
                + check_orphan(users, access, service_accounts)
                + check_service_account_owners(users, access, service_accounts)
                + check_privileged(users, access, config)
                + check_sod(users, access, config)
                + check_cross_group(users, access)
                + check_dormant(users, access, as_of, config)
                + check_disabled_leaver_cleanup(users, access, as_of, config))
    # High first, then by account name, so output is stable.
    return sorted(findings, key=lambda f: (SEVERITY_ORDER[f[2]], f[0], f[1]))


# ---------- exceptions ----------
def apply_exceptions(findings, exceptions, as_of):
    """Split findings using the approved exceptions.

    An exception matches a finding by exact account and check name.
    Returns (kept, suppressed, expired, unused):
      kept        findings that stay (including ones whose exception has expired)
      suppressed  (finding, exception) pairs hidden by a current exception
      expired     exceptions that matched a finding but ran out (the finding is kept)
      unused      exceptions that matched no finding at all
    An exception is current up to and including its expiry date.
    """
    by_key = {(e["account"], e["check"]): e for e in exceptions}
    kept, suppressed, expired, matched = [], [], [], set()
    for f in findings:
        e = by_key.get((f[0], f[1]))
        if e is None:
            kept.append(f)
            continue
        matched.add((f[0], f[1]))
        if parse_date(e["expires"]) >= as_of:
            suppressed.append((f, e))
        else:
            kept.append((f[0], f[1], f[2], f"{f[3]} [exception expired {e['expires']}]"))
            expired.append(e)
    unused = [e for key, e in by_key.items() if key not in matched]
    return kept, suppressed, expired, unused


# ---------- output ----------
def write_suppressed(suppressed, path):
    """Write findings hidden by an exception, with who approved them and until when."""
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["account", "check", "severity", "reason",
                    "exception_reason", "approved_by", "expires"])
        for finding, e in suppressed:
            w.writerow(list(finding) + [e["reason"], e["approved_by"], e["expires"]])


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


def find_optional_file(explicit, users_path, filename):
    """Use the file named on the command line, else look next to the users file."""
    if explicit:
        return explicit
    candidate = Path(users_path).parent / filename
    return str(candidate) if candidate.is_file() else None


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
    p.add_argument("--service-accounts", default=None,
                   help="service-account inventory CSV (default: service_accounts.csv next to the users file, if it exists)")
    p.add_argument("--exceptions", default=None,
                   help="approved exceptions CSV (default: exceptions.csv next to the users file, if it exists)")
    p.add_argument("--output", default="findings.csv", help="where to write findings (default: findings.csv)")
    p.add_argument("--suppressed-output", default="suppressed.csv",
                   help="where to write findings hidden by an exception (default: suppressed.csv)")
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
        sa_path = find_optional_file(args.service_accounts, args.users, "service_accounts.csv")
        service_accounts = load_service_accounts(sa_path) if sa_path else None
        ex_path = find_optional_file(args.exceptions, args.users, "exceptions.csv")
        exceptions = load_exceptions(ex_path) if ex_path else None
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return EXIT_ERROR

    issues = validate(users, access, args.users, args.access)
    if service_accounts is not None:
        issues += validate_service_accounts(service_accounts, access, sa_path)
    if exceptions is not None:
        issues += validate_exceptions(exceptions, ex_path)
    for issue in issues:
        print(format_issue(issue), file=sys.stderr)
    errors = [i for i in issues if i.level == "error"]
    warnings = [i for i in issues if i.level == "warning"]
    if errors or (args.strict and warnings):
        blocking = len(errors) + (len(warnings) if args.strict else 0)
        print(f"Review not run: {blocking} input problem(s) must be fixed first.", file=sys.stderr)
        return EXIT_ERROR

    findings = run_checks(users, access, args.as_of, config, service_accounts)
    if exceptions is not None:
        findings, suppressed, expired, unused = apply_exceptions(findings, exceptions, args.as_of)
        write_suppressed(suppressed, args.suppressed_output)
    write_findings(findings, args.output)
    print(summary_line(findings))
    print(f"Details written to {args.output}")
    if exceptions is not None:
        print(f"Exceptions: {len(suppressed)} applied, {len(expired)} expired (finding kept), "
              f"{len(unused)} unused. Hidden findings written to {args.suppressed_output}")
        for e in expired:
            print(f"note: exception for {e['account']} / {e['check']} expired on {e['expires']}; "
                  "the finding is back", file=sys.stderr)
        for e in unused:
            print(f"note: exception for {e['account']} / {e['check']} matches no finding "
                  "(remove it?)", file=sys.stderr)
    if warnings:
        print(f"Note: {len(warnings)} input warning(s) (see above)")

    code = exit_code_for(findings, args.fail_on)
    if code == EXIT_FINDINGS:
        print(f"Exiting with code 1: findings at or above '{args.fail_on}' severity exist "
              "(use --fail-on never to disable).", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
