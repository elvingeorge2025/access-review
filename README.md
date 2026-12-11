# access-review

When a company changes shape, people leave or move, and their old access often stays behind. This tool compares an HR list with an access list and flags the risks.

> **Synthetic data only.** Every name, ID and system in this repo is invented. No real organisation's data is used.

## How to run

Requires Python 3.9+ and nothing else. Run everything from the repo root. On Windows, use `python` instead of `python3`.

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
| `--as-of` | today | review date (`YYYY-MM-DD`), used by the dormant check |

The sample data was built around 2026-12-11, so use `--as-of 2026-12-11` to get the output shown below. Without it the review runs against today's date and more accounts will count as dormant. The generator uses a fixed seed and is deterministic: `python3 scripts/make_fake_data.py` recreates the committed CSV files exactly.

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
| 3 | `privileged_wrong_person` | Medium / High | `privileged = yes` for someone outside IT or Security. High if their status is `moved` (rights likely left over from an old role), otherwise Medium. Leavers are left to check 1. |
| 4 | `cross_group_access` | Medium | A group A person can use a group B-only system, or the reverse. `shared` systems are fine. Moved people often show up here, since they keep access from their old group. |
| 5 | `dormant_account` | Low | No login for more than 90 days, or never. |

One account can appear under more than one check. That is intentional: each check is a separate question.

## Repo layout

```
access-review/
  README.md
  LICENSE
  data/                       fake users.csv, access.csv
  src/review.py               the Python tool
  scripts/summary.sh          Bash: counts findings by severity (cut | sort | uniq)
  scripts/make_fake_data.py   regenerates the fake data, with planted problems
  tests/test_review.py        6 small tests: one per check, plus bad-date handling
```

## Limitations

- Uses synthetic data and is **not production software**.
- Compares two flat CSV files. It does not connect to any real HR or identity system.
- The rules are simple on purpose: a fixed 90-day dormancy limit, and only IT and Security count as allowed to hold admin rights.
- Every row in `access.csv` is treated as a live account, since the file has no enabled/disabled flag.
- Business groups are just `A` and `B`. Real separation rules would be richer than that.
- Unreadable dates produce a warning and are ignored (a bad `end_date` is dropped; a bad `last_login` skips only the dormant check for that row). Duplicate IDs and other messy data are not validated beyond checking the required columns exist.

## Licence

MIT. See `LICENSE`.