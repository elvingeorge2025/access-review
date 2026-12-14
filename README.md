# access-review

[![tests](https://github.com/elvingeorge2025/access-review/actions/workflows/tests.yml/badge.svg)](https://github.com/elvingeorge2025/access-review/actions/workflows/tests.yml)

When a company changes shape, people leave or move, and their old access often stays behind. This tool compares an HR list with an access list and flags the risks.

> **Synthetic data only.** Every name, ID and system in this repo is invented. No real organisation's data is used.

## What it does

Imagine two companies merge. Some people leave, some move teams, and their old system access doesn't always get removed. This tool reads two lists, one from HR and one of system accounts, and flags the accounts that look wrong.

**Example:** Rosa Dunn left the company on 23 September 2026, but her email account was used again on 11 November. The tool flags that as **High** risk so an analyst can check it.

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
| `--output` | `findings.csv` | where findings are written |
| `--config` | `config.json` if it exists | policy file (see [Policy](#policy-configjson)) |
| `--as-of` | today | review date (`YYYY-MM-DD`), used by the dormant check |
| `--fail-on` | `high` | exit 1 if findings at or above this severity exist: `high`, `medium`, `low` or `never` |
| `--strict` | off | treat input warnings (such as bad dates) as errors |

The sample data was built around 2026-12-11, so use `--as-of 2026-12-11` to get the output shown below. Without it the review runs against today's date and more accounts will count as dormant. The generator uses a fixed seed and is deterministic: `python3 scripts/make_fake_data.py` recreates the committed CSV files exactly.

## Exit codes

So the tool can run in automation (a pipeline, a scheduled job, a pre-merge check):

| Code | Meaning |
|------|---------|
| `0` | The review ran and nothing at or above `--fail-on` was found. |
| `1` | The review ran and findings at or above `--fail-on` exist (default: any High). |
| `2` | The review did **not** run: bad input data, bad config, or bad arguments. |

Code `2` is kept separate from `1` on purpose: "the data is broken" and "the data has problems" need different responses. The sample data has High findings, so it exits `1`. Check it with `echo $?` in Bash or `$LASTEXITCODE` in PowerShell. Use `--fail-on never` to always exit `0`.

```yaml
# example pipeline step
- run: python src/review.py --fail-on high
```

## Input validation

Before any check runs, both files are validated, and every problem is reported with its file, row number and ID. All problems are listed at once, not just the first.

```
error: data/users.csv row 4: E1: duplicate employee_id (first seen on row 2)
warning: data/access.csv row 9: a9: unreadable last_login '31/12/2026' (expected YYYY-MM-DD), dormant check skipped for this row
```

| Problem | Level | What happens |
|---------|-------|--------------|
| Duplicate `employee_id` or `account` | error | Review not run, exit `2` |
| Missing required field, or a row with extra values | error | Review not run, exit `2` |
| Invalid `status`, `business_group`, `privileged` or `system_group` value | error | Review not run, exit `2` |
| Empty HR list (everything would look like an orphan) | error | Review not run, exit `2` |
| Unreadable `end_date` | warning | Value ignored, review runs |
| Unreadable `last_login` | warning | Dormant check skipped for that row only. The other four checks still run, so a leaver is never missed because of a typo. |
| `leaver` or `moved` with a blank `end_date` | warning | Review runs |

Errors stop the run because they make the HR-to-access join unreliable. Warnings affect one value only. With `--strict`, warnings stop the run too. A blank `employee_id` in the access list is **not** an error: it is exactly what the orphan check looks for. The loader also accepts files saved by Excel (UTF-8 with BOM) and ignores differences in case (`Leaver`, `YES`).

## Policy (`config.json`)

The policy lives in a small JSON file instead of the code:

```json
{
  "dormant_days": 90,
  "privileged_departments": ["IT", "Security"]
}
```

| Setting | Meaning |
|---------|---------|
| `dormant_days` | An account with no login for more than this many days is dormant. Whole number, 1 or more. |
| `privileged_departments` | Departments allowed to hold admin rights. Matching ignores case. An empty list means nobody is allowed. |

Both settings are optional. A missing file means the built-in defaults above. Unknown setting names, wrong types and invalid JSON are rejected with a clear message, so a typo cannot silently change the policy. Use `--config path/to/file.json` for a different policy.

## Optional: web interface

A small [Streamlit](https://streamlit.io) app gives the same review a point-and-click interface: summary cards, severity and check filters, search, a colour-coded table and a CSV download. The sidebar has live controls for the policy (dormancy days and which departments may hold admin rights). It uses the same loading, validation and checks as the command-line tool.

```bash
pip install -r requirements.txt
streamlit run src/app.py
```

Use the sidebar to run on the built-in sample data or upload your own `users.csv` and `access.csv`. The core tool does not need Streamlit; only the web interface does. Do not upload real employee data to a public demo.

## Sample output

```
$ python3 src/review.py --as-of 2026-12-11
24 findings: 9 High, 8 Medium, 7 Low
Details written to findings.csv
```

`findings.csv` (first rows):

```
account,check,severity,reason
crm-a-e9002,orphan_account,High,No matching employee for ID 'E9002' on CRM-A
email-e1011,leaver_active,High,Rosa Dunn left on 2026-09-23 but still has viewer access to Email (logged in 2026-11-11 after leaving)
claims-b-e1014,privileged_wrong_person,High,"Priya Brook (Finance) holds privileged admin on Claims-B: moved role, admin rights likely left over"
claims-b-e1030,cross_group_access,Medium,Liam Ellis is in group A but can use Claims-B (group B only)
email-e1020,dormant_account,Low,No login for 120 days on Email (last 2026-08-13)
```

`scripts/summary.sh` gives the same totals from the CSV:

```
      9 High
      8 Medium
      7 Low
---
24 findings: 9 High, 8 Medium, 7 Low
```

## Input files

- `users.csv`: `employee_id, name, department, status (active|leaver|moved), end_date, business_group (A|B)`
- `access.csv`: `account, employee_id, system, role, privileged (yes|no), last_login, system_group (A|B|shared)`

Dates are `YYYY-MM-DD`. A blank `last_login` means the account never logged in.

## The five checks

| # | Check | Severity | Rule |
|---|-------|----------|------|
| 1 | `leaver_active` | High | HR says `leaver`, but the account still exists. The reason notes if they logged in after their end date. |
| 2 | `orphan_account` | High | The account's employee ID is blank or not in the HR list. |
| 3 | `privileged_wrong_person` | Medium / High | `privileged = yes` for someone outside the privileged departments. High if their status is `moved` (rights likely left over from an old role), otherwise Medium. Leavers are left to check 1. |
| 4 | `cross_group_access` | Medium | A group A person can use a group B-only system, or the reverse. `shared` systems are fine. Moved people often show up here, since they keep access from their old group. |
| 5 | `dormant_account` | Low | No login for more than `dormant_days` days (default 90), or never. |

One account can appear under more than one check. That is intentional: each check is a separate question.

## Tests and CI

```bash
pip install -r requirements-dev.txt
python3 -m pytest
```

60 tests cover the five checks, input validation (duplicates, missing and invalid values, ragged rows, bad dates, BOM files, blank lines), the policy file, exit codes and strict mode, and a golden test that the sample data gives exactly 24 findings (9 High, 8 Medium, 7 Low).

GitHub Actions runs the tests on Python 3.9, 3.12 and 3.13 on every push and pull request. It also runs the tool on the sample data and checks that it exits `1` with the expected summary, and that `--fail-on never` exits `0`.

## Repo layout

```
access-review/
  README.md
  LICENSE
  config.json                 policy: dormancy limit and privileged departments
  requirements.txt            only needed for the web interface
  requirements-dev.txt        pytest
  .github/workflows/tests.yml CI: tests plus a run on the sample data
  data/                       fake users.csv, access.csv
  src/review.py               the Python tool
  src/app.py                  optional web interface (Streamlit)
  scripts/summary.sh          Bash: counts findings by severity (cut | sort | uniq)
  scripts/make_fake_data.py   regenerates the fake data, with planted problems
  tests/                      60 tests: checks, validation, config, CLI and exit codes
```

## Limitations

- Uses synthetic data and is **not production software**.
- Compares two flat CSV files. It does not connect to any real HR or identity system.
- The policy is deliberately simple: one dormancy limit and one list of departments allowed to hold admin rights. There are no per-system or per-role rules, and no approved-exception list.
- Every row in `access.csv` is treated as a live account, since the file has no enabled/disabled flag.
- Business groups are just `A` and `B`. Real separation rules would be richer than that.
- Validation catches structural problems (duplicates, missing or invalid values, bad dates). It cannot tell whether the data is *true*, for example whether HR has the right status for someone.
- The output is a first pass for an analyst. A person should confirm each finding before any access is removed.

## Licence

MIT. See `LICENSE`.
