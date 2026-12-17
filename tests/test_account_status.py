"""Step 1: enabled/disabled accounts."""
from datetime import date

import pytest

import review

AS_OF = date(2026, 12, 11)
USERS_HDR = "employee_id,name,department,status,end_date,business_group"
ACCESS_HDR = "account,employee_id,system,role,privileged,last_login,system_group"


def user(emp="E1", status="active", end="", dept="Sales", group="A"):
    return {"employee_id": emp, "name": "Ann", "department": dept, "status": status,
            "end_date": end, "business_group": group}


def acc(account="a1", emp="E1", system="ERP-A", priv="no", login="2026-12-01",
        sgroup="A", status="enabled"):
    return {"account": account, "employee_id": emp, "system": system, "role": "admin",
            "privileged": priv, "last_login": login, "system_group": sgroup,
            "account_status": status}


# ---------- leavers ----------
def test_enabled_leaver_account_is_high_disabled_is_not():
    users = [user(status="leaver", end="2026-12-01")]
    assert len(review.check_leaver_active(users, [acc(status="enabled")])) == 1
    assert review.check_leaver_active(users, [acc(status="disabled")]) == []


def test_disabled_leaver_account_inside_retention_window_is_fine():
    users = [user(status="leaver", end="2026-09-23")]            # 79 days ago
    assert review.check_disabled_leaver_cleanup(users, [acc(status="disabled")], AS_OF) == []


def test_disabled_leaver_account_after_retention_window_is_low():
    users = [user(status="leaver", end="2026-07-26")]            # 138 days ago
    result = review.check_disabled_leaver_cleanup(users, [acc(status="disabled")], AS_OF)
    assert [(f[1], f[2]) for f in result] == [("leaver_disabled_cleanup", "Low")]
    assert "138 days" in result[0][3]


@pytest.mark.parametrize("end, flagged", [("2026-09-12", False),   # exactly 90 days
                                          ("2026-09-11", True)])   # 91 days
def test_retention_boundary(end, flagged):
    users = [user(status="leaver", end=end)]
    result = review.check_disabled_leaver_cleanup(users, [acc(status="disabled")], AS_OF)
    assert bool(result) is flagged


def test_retention_days_setting_is_used():
    users = [user(status="leaver", end="2026-12-01")]            # 10 days ago
    cfg = {"disabled_retention_days": 5}
    assert len(review.check_disabled_leaver_cleanup(users, [acc(status="disabled")], AS_OF, cfg)) == 1


def test_cleanup_is_skipped_when_end_date_is_missing():
    users = [user(status="leaver", end="")]
    assert review.check_disabled_leaver_cleanup(users, [acc(status="disabled")], AS_OF) == []


def test_cleanup_ignores_enabled_accounts_and_non_leavers():
    users = [user("E1", status="leaver", end="2026-01-01"), user("E2")]
    access = [acc("a1", "E1", status="enabled"), acc("a2", "E2", status="disabled")]
    assert review.check_disabled_leaver_cleanup(users, access, AS_OF) == []


# ---------- other checks skip disabled accounts ----------
def test_disabled_account_is_exempt_from_privileged_cross_group_and_dormant():
    users = [user(dept="Finance", group="B")]                     # Finance admin, group B on a group A system
    row = acc(priv="yes", login="2025-01-01", status="disabled")  # and unused for a year
    assert review.check_privileged(users, [row]) == []
    assert review.check_cross_group(users, [row]) == []
    assert review.check_dormant(users, [row], AS_OF) == []


def test_the_same_account_enabled_is_flagged_by_all_three():
    users = [user(dept="Finance", group="B")]
    row = acc(priv="yes", login="2025-01-01", status="enabled")
    assert review.check_privileged(users, [row])
    assert review.check_cross_group(users, [row])
    assert review.check_dormant(users, [row], AS_OF)


def test_orphan_is_high_when_enabled_and_low_when_disabled():
    enabled = review.check_orphan([], [acc("a1", "NOBODY", status="enabled")])
    disabled = review.check_orphan([], [acc("a2", "NOBODY", status="disabled")])
    assert enabled[0][2] == "High"
    assert disabled[0][2] == "Low" and "disabled" in disabled[0][3]


def test_rows_without_an_account_status_count_as_enabled():
    row = acc()
    del row["account_status"]
    assert review.is_enabled(row) is True


# ---------- loading and validation ----------
def test_account_status_column_is_optional(tmp_path):
    (tmp_path / "a.csv").write_text(ACCESS_HDR + "\na1,E1,Email,viewer,no,2026-12-01,shared\n")
    assert review.load_access(tmp_path / "a.csv")[0]["account_status"] == "enabled"


def test_blank_and_mixed_case_status_are_normalised(tmp_path):
    (tmp_path / "a.csv").write_text(ACCESS_HDR + ",account_status\n"
                                    "a1,E1,Email,viewer,no,2026-12-01,shared,\n"
                                    "a2,E1,VPN,viewer,no,2026-12-01,shared,DISABLED\n")
    rows = review.load_access(tmp_path / "a.csv")
    assert [r["account_status"] for r in rows] == ["enabled", "disabled"]


def test_invalid_account_status_is_a_validation_error():
    issues = review.validate_access([acc(status="suspended")])
    assert any(i.level == "error" and "account_status 'suspended'" in i.message for i in issues)


def test_retention_setting_is_validated(tmp_path):
    path = tmp_path / "c.json"
    path.write_text('{"disabled_retention_days": -1}')
    with pytest.raises(ValueError, match="disabled_retention_days"):
        review.load_config(path)
    path.write_text('{"disabled_retention_days": 0}')
    assert review.load_config(path)["disabled_retention_days"] == 0


# ---------- end to end ----------
def test_a_disabled_leaver_alone_does_not_fail_the_run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "u.csv").write_text(USERS_HDR + "\nE1,Ann,Sales,leaver,2026-12-01,A\n")
    (tmp_path / "a.csv").write_text(ACCESS_HDR + ",account_status\n"
                                    "a1,E1,Email,viewer,no,2026-11-01,shared,disabled\n")
    code = review.main(["--users", "u.csv", "--access", "a.csv", "--output", "o.csv",
                        "--as-of", "2026-12-11"])
    assert code == 0
