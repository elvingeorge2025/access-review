# access-review

[![tests](https://github.com/elvingeorge2025/access-review/actions/workflows/tests.yml/badge.svg)](https://github.com/elvingeorge2025/access-review/actions/workflows/tests.yml)

When a company changes shape, people leave or move, and their old access often stays behind. This tool compares an HR list with an access list and flags the risks.

> **Synthetic data only.** Every name, ID and system in this repo is invented. No real organisation's data is used.

## What it does

Imagine two companies merge. Some people leave, some move teams, and their old system access doesn't always get removed. This tool reads two lists, one from HR and one of system accounts, and flags the accounts that look wrong.

**Example:** Rosa Dunn left the company on 23 September 2026, but her ERP account is still enabled and was used on 29 November. The tool flags that as **High** risk so an analyst can check it.

Each finding is rated High, Medium or Low and saved to a CSV file with a one-line reason. The tool can also fail a pipeline when High findings exist (see [Exit codes](#exit-codes)).

## How to run

The command-line tool requires Python 3.9+ and nothing else. Run everything from the repo root. On Windows, use `python` instead of `python3`.

```bash
# 0. Get the code
git clone https://github.com/elvingeorge2025/access-review.git
cd access-review

# 1. Run the review (writes findings.csv and prints a summary)
python3 src/review.py --as-of 2026-12-11

# 2. Count findings by severity with Bash
bash scripts/summary.sh findings.csv

# 3. Run the tests (needs: pip install pytest)
python3 -m pytest
```

Options for `review.py`:

| Flag | Default | Meaning |
|------|---------|---------|
| `--users` | `data/users.csv` | HR list |
| `--access` | `data/access.csv` | access list |
| `--service-accounts` | `service_accounts.csv` next to the users file, if it exists | known service accounts and their owners |
| `--exceptions` | `exceptions.csv` next to the users file, if it exists | approved exceptions |
| `--output` | `findings.csv` | where findings are written |
| `--suppressed-output` | `suppressed.csv` | where findings hidden by an exception are written |
| `--config` | `config.json` if it exists | policy file (see [Policy](#policy-configjson)) |
| `--as-of` | today | review date (`YYYY-MM-DD`), used by the dormant and clean-up checks |
| `--fail-on` | `high` | exit 1 if findings at or above this severity exist: `high`, `medium`, `low` or `never` |
| `--strict` | off | treat input warnings (such as bad dates) as errors |

The sample data was built around 2026-12-11, so use `--as-of 2026-12-11` to get the output shown below. Without it the review runs against today's date and more accounts will count as dormant. The generator uses a fixed seed and is deterministic: `python3 scripts/make_fake_data.py` recreates the committed data files exactly.

## Exit codes

So the tool can run in automation (a pipeline, a scheduled job, a pre-merge check):

| Code | Meaning |
|------|---------|
| `0` | The review ran and nothing at or above `--fail-on` was found. |
| `1` | The review ran and findings at or above `--fail-on` exist (default: any High). |
| `2` | The review did **not** run: bad input data, bad config, or bad arguments. |

Code `2` is kept separate from `1` on purpose: "the data is broken" and "the data has problems" need different responses. The sample data has High findings, so it exits `1`. Check it with `echo $?` in Bash or `$LASTEXITCODE` in PowerShell. Use `--fail-on never` to always exit `0`. Findings hidden by a current exception do not count.

```yaml
# example pipeline step
- run: python src/review.py --fail-on high
```

## Input validation

Before any check runs, the input files are validated, and every problem is reported with its file, row number and ID. All problems are listed at once, not just the first.

```
error: data/users.csv row 4: E1: duplicate employee_id (first seen on row 2)
warning: data/access.csv row 9: a9: unreadable last_login '31/12/2026' (expected YYYY-MM-DD), dormant check skipped for this row
```

| Problem | Level | What happens |
|---------|-------|--------------|
| Duplicate `employee_id` or `account` | error | Review not run, exit `2` |
| Missing required field, or a row with extra values | error | Review not run, exit `2` |
| Invalid `status`, `business_group`, `privileged` or `system_group` value | error | Review not run, exit `2` |
| Invalid `account_status` (not `enabled` or `disabled`) | error | Review not run, exit `2` |
| Service-account inventory: missing owner or purpose, duplicate account | error | Review not run, exit `2` |
| Exceptions: missing field, unknown check name, unreadable or missing expiry date, duplicate account and check | error | Review not run, exit `2` |
| Empty HR list (everything would look like an orphan) | error | Review not run, exit `2` |
| Unreadable `end_date` | warning | Value ignored, review runs |
| Unreadable `last_login` | warning | Dormant check skipped for that row only. The other checks still run, so a leaver is never missed because of a typo. |
| `leaver` or `moved` with a blank `end_date` | warning | Review runs |
| Service account listed in the inventory but missing from `access.csv` | warning | Stale entry, review runs |

Errors stop the run because they make the results unreliable. Warnings affect one value only. With `--strict`, warnings stop the run too. A blank `employee_id` in the access list is **not** an error: it is exactly what the orphan check looks for. The loader also accepts files saved by Excel (UTF-8 with BOM) and ignores differences in case (`Leaver`, `YES`).

## Policy (`config.json`)

The policy lives in a small JSON file instead of the code:

```json
{
  "dormant_days": 90,
  "disabled_retention_days": 90,
  "privileged_departments": ["IT", "Security"],
  "sod_rules": [
    {"name": "request_and_approve", "roles": ["requester", "approver"], "same_system": true, "severity": "High"},
    {"name": "admin_and_approve", "roles": ["admin", "approver"], "same_system": true, "severity": "High"},
    {"name": "edit_and_approve", "roles": ["editor", "approver"], "same_system": true, "severity": "Medium"}
  ]
}
```

| Setting | Meaning |
|---------|---------|
| `dormant_days` | An enabled account with no login for more than this many days is dormant. Whole number, 1 or more. |
| `disabled_retention_days` | How long a leaver's disabled account may exist before it should be deleted. Whole number, 0 or more. |
| `privileged_departments` | Departments allowed to hold admin rights. Matching ignores case. An empty list means nobody is allowed. |
| `sod_rules` | Role combinations one person must not hold (see [Segregation of duties](#segregation-of-duties)). `[]` turns the check off. |

All settings are optional. A missing file or setting means the built-in default. Unknown setting names, wrong types and invalid JSON are rejected with a clear message, so a typo cannot silently change the policy. Use `--config path/to/file.json` for a different policy.

## Account status

`access.csv` can have an `account_status` column (`enabled` or `disabled`). If the column is missing or a value is blank, the account counts as enabled. A disabled account cannot be used, so it is treated differently:

| | Enabled | Disabled |
|---|---|---|
| Account of a leaver | High (`leaver_active`) | Fine for `disabled_retention_days` (default 90) after they left. After that, Low (`leaver_disabled_cleanup`): it should have been deleted. |
| No matching employee | High | Low |
| Privileged, cross-group, dormant checks | Applied | Skipped |

## Service accounts

Machine accounts belong to no employee, so every one would show up as an orphan. `service_accounts.csv` lists the known ones and who is responsible:

```
account,owner_employee_id,purpose
svc-batch-legacy,E1001,Nightly batch job
```

An account in the inventory is **not** an orphan. Instead its owner is checked: if the owner has left, or is not in the HR list, that is a High finding (`service_account_owner`), because nobody is accountable for the account. The tool looks for `service_accounts.csv` in the same folder as the users file, or use `--service-accounts`. An inventory entry with no matching account in `access.csv` is reported as a warning (a stale entry).

## Segregation of duties

One person should not be able to complete both halves of a sensitive process. The rules live in `config.json`:

```json
{"name": "request_and_approve", "roles": ["requester", "approver"], "same_system": true, "severity": "High"}
```

| Field | Meaning |
|---|---|
| `name` | A label shown in the finding |
| `roles` | Two or more roles that must not be held together (matching ignores case) |
| `same_system` | `true`: the roles must be on the same system. `false`: on any systems. Default `true`. |
| `severity` | `High`, `Medium` or `Low`. Default `Medium`. |

A person holds a role through a row in `access.csv`, so two rows for the same person (for example `billing-a-e1033-req` as `requester` and `billing-a-e1033-apv` as `approver`) are a conflict. Only enabled accounts of active or moved staff count. The finding is reported on the first account involved, and the reason names all of them. Three rules ship by default: request and approve, admin and approve, edit and approve. Set `"sod_rules": []` to turn the check off.

## Exceptions

Sometimes a finding is accepted on purpose. `exceptions.csv` records that, with who approved it and when it ends:

```
account,check,reason,approved_by,expires
claims-b-e1030,cross_group_access,Covers a Claims-B project until March,Head of Sales,2027-03-31
```

| Situation | What happens |
|---|---|
| Exception is current (`expires` is today or later) | The finding is removed from `findings.csv` and does not count towards the exit code. It is listed, with the reason and approver, in `suppressed.csv`. |
| Exception has expired | The finding comes back, with `[exception expired DATE]` added to its reason, and a note is printed. |
| Exception matches no finding | A note is printed, so stale exceptions get cleaned up. |

Every exception needs a reason, an approver and an expiry date, so nothing is excepted forever. An exception matches one account and one check by exact name, and an unknown check name is an error, so a typo can never silently do nothing. The tool looks for `exceptions.csv` in the same folder as the users file, or use `--exceptions`.

## Optional: web interface

A small [Streamlit](https://streamlit.io) app gives the same review a point-and-click interface: summary cards, severity and check filters, search, a colour-coded table and a CSV download. The sidebar has live controls for the policy. It uses the same loading, validation and checks as the command-line tool.

```bash
pip install -r requirements.txt
streamlit run src/app.py
```

Use the sidebar to run on the built-in sample data or upload your own files. The core tool does not need Streamlit; only the web interface does. Do not upload real employee data to a public demo.

## Sample output

```
$ python3 src/review.py --as-of 2026-12-11
26 findings: 9 High, 8 Medium, 9 Low
Details written to findings.csv
Exceptions: 2 applied, 1 expired (finding kept), 1 unused. Hidden findings written to suppressed.csv
```

`findings.csv` (one example of each kind):

```
account,check,severity,reason
crm-a-e9002,orphan_account,High,No matching employee for ID 'E9002' on CRM-A
erp-a-e1011,leaver_active,High,Rosa Dunn left on 2026-09-23 but still has editor access to ERP-A (logged in 2026-11-29 after leaving)
ticketing-e1023,leaver_disabled_cleanup,Low,Tara Hale's account on Ticketing is disabled but still exists 138 days after leaving (retention limit 90 days)
svc-backup-job,service_account_owner,High,Owner Aiden Hale left on 2026-08-23; nobody is accountable for this service account (Directory backup)
claims-b-e1014,privileged_wrong_person,High,"Priya Brook (Finance) holds privileged admin on Claims-B: moved role, admin rights likely left over"
billing-a-e1033-apv,sod_conflict,High,Aiden Brook holds conflicting roles on Billing-A: requester (billing-a-e1033-req) and approver (billing-a-e1033-apv) [request_and_approve]
billing-a-e1044,cross_group_access,Medium,Carlos Ellis is in group B but can use Billing-A (group A only)
email-e1020,dormant_account,Low,No login for 120 days on Email (last 2026-08-13) [exception expired 2026-11-30]
```

`scripts/summary.sh` gives the same totals from the CSV:

```
      9 Low
      9 High
      8 Medium
---
26 findings: 9 High, 8 Medium, 9 Low
```

## Input files

- `users.csv`: `employee_id, name, department, status (active|leaver|moved), end_date, business_group (A|B)`
- `access.csv`: `account, employee_id, system, role, privileged (yes|no), last_login, system_group (A|B|shared)`, and optionally `account_status (enabled|disabled)`
- `service_accounts.csv` (optional): `account, owner_employee_id, purpose`
- `exceptions.csv` (optional): `account, check, reason, approved_by, expires`

Dates are `YYYY-MM-DD`. A blank `last_login` means the account never logged in.

## The checks

| Check | Severity | Rule |
|-------|----------|------|
| `leaver_active` | High | HR says `leaver`, but the account is still **enabled**. The reason notes if they logged in after their end date. |
| `leaver_disabled_cleanup` | Low | A leaver's account is disabled but still exists more than `disabled_retention_days` after they left. |
| `orphan_account` | High (Low if disabled) | The account's employee ID is blank or not in the HR list, and the account is not in the service-account inventory. |
| `service_account_owner` | High | A listed service account's owner has left or is not in the HR list. |
| `privileged_wrong_person` | Medium / High | `privileged = yes` for someone outside the privileged departments. High if their status is `moved` (rights likely left over from an old role), otherwise Medium. Leavers are left to `leaver_active`. |
| `sod_conflict` | per rule | One person holds a conflicting pair of roles, such as requester and approver on the same system. |
| `cross_group_access` | Medium | A group A person can use a group B-only system, or the reverse. `shared` systems are fine. Moved people often show up here, since they keep access from their old group. |
| `dormant_account` | Low | No login for more than `dormant_days` days (default 90), or never. |

One account can appear under more than one check. That is intentional: each check is a separate question.

## Tests and CI

```bash
pip install -r requirements-dev.txt
python3 -m pytest
```

160 tests cover every check, input validation, the policy file, exit codes and strict mode, and a golden test that the sample data gives exactly 26 findings (9 High, 8 Medium, 9 Low).

GitHub Actions runs the tests on Python 3.9, 3.12 and 3.13 on every push and pull request. It also runs the tool on the sample data and checks that it exits `1` with the expected summary, and that `--fail-on never` exits `0`.

## Repo layout

```
access-review/
  README.md
  LICENSE
  config.json                 policy: dormancy limit, retention, privileged departments, SoD rules
  requirements.txt            only needed for the web interface
  requirements-dev.txt        pytest
  .github/workflows/tests.yml CI: tests plus a run on the sample data
  data/users.csv, access.csv  fake HR and access lists
  data/service_accounts.csv   fake service-account inventory
  data/exceptions.csv         fake approved exceptions
  src/review.py               the Python tool
  src/app.py                  optional web interface (Streamlit)
  scripts/summary.sh          Bash: counts findings by severity (cut | sort | uniq)
  scripts/make_fake_data.py   regenerates the fake data, with planted problems
  tests/                      160 tests
```

## Limitations

- Uses synthetic data and is **not production software**.
- Compares flat CSV files. It does not connect to any real HR or identity system.
- The policy is deliberately simple: one dormancy limit, one list of departments allowed to hold admin rights, and a few role-pair rules for segregation of duties. There are no per-system rules.
- Account status is a plain `enabled`/`disabled` flag. Locked, expired and similar states are not modelled.
- Business groups are just `A` and `B`. Real separation rules would be richer than that.
- Segregation of duties works on the role labels in `access.csv` only. It does not look inside a system's own permission model.
- Exceptions match one account and one check by exact name, and the tool trusts what the file says: it does not verify that anyone really approved it.
- Validation catches structural problems (duplicates, missing or invalid values, bad dates). It cannot tell whether the data is *true*, for example whether HR has the right status for someone.
- The output is a first pass for an analyst. A person should confirm each finding before any access is removed.

## Licence

MIT. See `LICENSE`.
