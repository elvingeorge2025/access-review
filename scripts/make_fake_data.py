#!/usr/bin/env python3
"""Generate the synthetic data/users.csv and data/access.csv.

Everything here is invented. Names, IDs and systems do not come from any
real organisation. Problems are planted on purpose so each check has
something to find. The random seed is fixed, so the output is reproducible.
"""
import csv
import itertools
import random
from datetime import date, timedelta
from pathlib import Path

random.seed(42)
AS_OF = date(2026, 12, 11)  # the "today" the sample data is built around
OUT = Path(__file__).resolve().parent.parent / "data"

FIRST = ["Aiden", "Bianca", "Carlos", "Dara", "Elena", "Farid", "Grace", "Hugo",
         "Ines", "Jamal", "Katya", "Liam", "Maya", "Noor", "Oscar", "Priya",
         "Quinn", "Rosa", "Sven", "Tara"]
LAST = ["Alder", "Brook", "Calder", "Dunn", "Ellis", "Frost", "Grant", "Hale",
        "Ivers", "Jonas"]

# 50 people: IT first, then Security, then the rest.
DEPTS = (["IT"] * 6 + ["Security"] * 4 + ["Finance"] * 9 + ["HR"] * 5
         + ["Sales"] * 10 + ["Operations"] * 11 + ["Legal"] * 5)

SYSTEMS = {
    "ERP-A": "A", "CRM-A": "A", "Billing-A": "A",
    "Ledger-B": "B", "Risk-B": "B", "Claims-B": "B",
    "Email": "shared", "Intranet": "shared", "VPN": "shared",
    "Ticketing": "shared", "Directory": "shared",
}
ROLES = ["viewer", "editor", "analyst", "approver"]

LEAVERS = {"E1011", "E1017", "E1023", "E1031", "E1042"}
MOVED = {"E1014", "E1026", "E1038"}


def systems_for(group):
    return [s for s, g in SYSTEMS.items() if g in (group, "shared")]


def days_ago(n):
    return (AS_OF - timedelta(days=n)).isoformat()


def recent():
    return days_ago(random.randint(1, 60))


# ---------- users ----------
names = random.sample(list(itertools.product(FIRST, LAST)), 50)
users = []
old_group = {}
for i, (dept, (f, l)) in enumerate(zip(DEPTS, names)):
    emp = f"E{1001 + i}"
    group = random.choice("AB")
    status, end = "active", ""
    if emp in LEAVERS:
        status, end = "leaver", days_ago(random.randint(20, 150))
    elif emp in MOVED:
        status, end = "moved", days_ago(random.randint(30, 90))
        old_group[emp] = group
        group = "B" if group == "A" else "A"  # they moved to the other group
    users.append({"employee_id": emp, "name": f"{f} {l}", "department": dept,
                  "status": status, "end_date": end, "business_group": group})
U = {u["employee_id"]: u for u in users}

# ---------- access ----------
rows, used = [], set()


def add(emp, system, role, priv, login, account=None, status="enabled"):
    account = account or f"{system.lower()}-{emp.lower()}"
    used.add((emp, system))
    rows.append({"account": account, "employee_id": emp, "system": system,
                 "role": role, "privileged": priv, "last_login": login,
                 "system_group": SYSTEMS[system], "account_status": status})


def other_group_system(group):
    other = "B" if group == "A" else "A"
    return random.choice([s for s, g in SYSTEMS.items() if g == other])


def own_group_system(group):
    return random.choice([s for s, g in SYSTEMS.items() if g == group])


# Planted: leavers that still have access (E1042 has none, so it is clean).
leaver_plan = {
    "E1011": [("Email", "viewer", "no", days_ago(30)),
              (own_group_system(U["E1011"]["business_group"]), "editor", "no", days_ago(12))],
    "E1017": [("VPN", "viewer", "no", days_ago(6))],
    "E1023": [("Ticketing", "admin", "yes", days_ago(50))],
    "E1031": [(own_group_system(U["E1031"]["business_group"]), "editor", "no", days_ago(75))],
}
for emp, plans in leaver_plan.items():
    for system, role, priv, login in plans:
        add(emp, system, role, priv, login)

# Planted: moved people keep their old-group access (cross-group), one with admin.
for emp in sorted(MOVED):  # sorted: set order varies between runs
    g = U[emp]["business_group"]
    add(emp, "Email", "viewer", "no", recent())
    add(emp, own_group_system(g), "editor", "no", recent())
    old = old_group[emp]
    old_sys = own_group_system(old)
    if emp == "E1014":
        add(emp, old_sys, "admin", "yes", days_ago(20))   # also privileged for wrong person
    else:
        add(emp, old_sys, "editor", "no", days_ago(random.randint(5, 40)))

# Planted: orphan accounts (no matching employee).
rows.append({"account": "svc-batch-legacy", "employee_id": "", "system": "ERP-A",
             "role": "admin", "privileged": "yes", "last_login": days_ago(15),
             "system_group": "A", "account_status": "enabled"})
add("E9001", "Intranet", "editor", "no", days_ago(200), account="intranet-e9001")
add("E9002", "CRM-A", "viewer", "no", days_ago(8), account="crm-a-e9002")

# Planted: privileged access held outside IT / Security (active staff).
for emp in ("E1012", "E1028"):
    g = U[emp]["business_group"]
    add(emp, "ERP-A" if g == "A" else "Ledger-B", "admin", "yes", recent())

# Planted: cross-group access for active staff.
for emp in ("E1030", "E1036", "E1044"):
    add(emp, other_group_system(U[emp]["business_group"]), "viewer", "no", recent())

# Baseline: everyone else gets clean, normal access.
for u in users:
    emp = u["employee_id"]
    if u["status"] != "active":
        continue
    add(emp, "Email", "viewer", "no", recent())
    add(emp, own_group_system(u["business_group"]), random.choice(ROLES), "no", recent())
    if u["department"] in ("IT", "Security"):
        add(emp, "Directory", "admin", "yes", recent())

# Top up to exactly 150 rows with ordinary access.
active = [u for u in users if u["status"] == "active" and u["department"] not in ("IT", "Security")
          and u["employee_id"] not in ("E1012", "E1028", "E1030", "E1036", "E1044")]
while len(rows) < 150:
    u = random.choice(active)
    system = random.choice(systems_for(u["business_group"]))
    if (u["employee_id"], system) in used:
        continue
    add(u["employee_id"], system, random.choice(ROLES), "no", recent())

# Planted: dormant accounts (stale login, plus one that never logged in).
by_account = {r["account"]: r for r in rows}
for acct, ago in (("email-e1020", 120), ("email-e1021", 95), ("email-e1033", 210),
                  ("email-e1040", 400), ("email-e1048", 150)):
    by_account[acct]["last_login"] = days_ago(ago)
by_account["email-e1049"]["last_login"] = ""

# ---------- Phase 2, step 1: account status ----------
# Everything added from here on uses no random numbers, so every row above
# stays exactly as it was.
def days_since_left(emp):
    return (AS_OF - date.fromisoformat(U[emp]["end_date"])).days

assert days_since_left("E1011") <= 90 < days_since_left("E1023")
# Left recently: a disabled account is expected for now, so no finding.
by_account["email-e1011"]["account_status"] = "disabled"
# Left long ago: it should have been deleted by now, so a Low clean-up finding.
by_account["ticketing-e1023"]["account_status"] = "disabled"
# A disabled account with no owner: Low, not High.
add("E9003", "Intranet", "viewer", "no", days_ago(300), account="legacy-ftp-e9003", status="disabled")

# ---------- Phase 2, step 2: service accounts ----------
# Machine accounts have no employee ID. The inventory says who owns each one.
service_accounts = [
    # known and owned by an active IT person: fine
    {"account": "svc-batch-legacy", "owner_employee_id": "E1001", "purpose": "Nightly batch job (legacy ERP)"},
    {"account": "svc-report-etl", "owner_employee_id": "E1002", "purpose": "Reporting data load"},
    # the owner has left: High
    {"account": "svc-backup-job", "owner_employee_id": "E1017", "purpose": "Directory backup"},
    # the owner is not in the HR list: High
    {"account": "svc-claims-feed", "owner_employee_id": "E9999", "purpose": "Claims data feed"},
]
add("", "Billing-A", "analyst", "no", days_ago(1), account="svc-report-etl")
add("", "Directory", "admin", "yes", days_ago(1), account="svc-backup-job")
add("", "Claims-B", "editor", "no", days_ago(2), account="svc-claims-feed")

# ---------- Phase 2, step 3: segregation of duties ----------
# A person holds a role through a row, so two rows on one system can be a conflict.
OWN_GROUP_SYSTEMS = {"A": ["Billing-A", "CRM-A", "ERP-A"], "B": ["Claims-B", "Ledger-B", "Risk-B"]}


def free_system(emp):
    """The first system of the person's own group where they have no account yet."""
    return next(s for s in OWN_GROUP_SYSTEMS[U[emp]["business_group"]] if (emp, s) not in used)


def add_role(emp, system, role, suffix, status="enabled"):
    add(emp, system, role, "no", days_ago(6),
        account=f"{system.lower()}-{emp.lower()}-{suffix}", status=status)


# Requester and approver on one system: High (request_and_approve).
sys33 = free_system("E1033")
add_role("E1033", sys33, "requester", "req")
add_role("E1033", sys33, "approver", "apv")
# An IT administrator who can also approve on the same system: High (admin_and_approve).
add_role("E1003", "Directory", "approver", "apv")
# Editor and approver on one system: Medium (edit_and_approve).
sys40 = free_system("E1040")
add_role("E1040", sys40, "editor", "edt")
add_role("E1040", sys40, "approver", "apv")
# Requester enabled, approver DISABLED: the person cannot use both, so no finding.
sys45 = free_system("E1045")
add_role("E1045", sys45, "requester", "req")
add_role("E1045", sys45, "approver", "apv", status="disabled")

# ---------- Phase 2, step 4: exceptions ----------
cross30 = next(r["account"] for r in rows if r["employee_id"] == "E1030"
               and r["system_group"] not in ("shared", U["E1030"]["business_group"]))
exceptions = [
    # Current: the finding is hidden, and listed in suppressed.csv.
    {"account": cross30, "check": "cross_group_access",
     "reason": "Covers a cross-group project until the end of Q1",
     "approved_by": "Head of Sales", "expires": "2027-03-31"},
    {"account": "directory-e1003", "check": "sod_conflict",
     "reason": "Compensating control: the Security team reviews every approval",
     "approved_by": "CISO", "expires": "2027-06-30"},
    # Expired before the review date: the finding comes back.
    {"account": "email-e1020", "check": "dormant_account",
     "reason": "Seasonal user, back in the new year",
     "approved_by": "Head of HR", "expires": "2026-11-30"},
    # Matches no finding (this account is not dormant): the tool says so.
    {"account": "email-e1001", "check": "dormant_account",
     "reason": "Left over from an old request",
     "approved_by": "IT Manager", "expires": "2027-06-30"},
]

# ---------- write ----------
OUT.mkdir(exist_ok=True)
with open(OUT / "users.csv", "w", newline="") as f:
    w = csv.DictWriter(f, lineterminator="\n", fieldnames=["employee_id", "name", "department", "status",
                                      "end_date", "business_group"])
    w.writeheader(); w.writerows(users)
with open(OUT / "access.csv", "w", newline="") as f:
    w = csv.DictWriter(f, lineterminator="\n", fieldnames=["account", "employee_id", "system", "role",
                                      "privileged", "last_login", "system_group",
                                      "account_status"])
    w.writeheader(); w.writerows(rows)
with open(OUT / "service_accounts.csv", "w", newline="") as f:
    w = csv.DictWriter(f, lineterminator="\n",
                       fieldnames=["account", "owner_employee_id", "purpose"])
    w.writeheader(); w.writerows(service_accounts)
with open(OUT / "exceptions.csv", "w", newline="") as f:
    w = csv.DictWriter(f, lineterminator="\n",
                       fieldnames=["account", "check", "reason", "approved_by", "expires"])
    w.writeheader(); w.writerows(exceptions)
print(f"Wrote {len(users)} users and {len(rows)} access rows to {OUT}")
