"""Five small tests, one per check. Run from the repo root with: python3 -m pytest"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import review  # noqa: E402

AS_OF = date(2026, 12, 11)


def user(emp, dept="Sales", status="active", group="A", end=""):
    return {"employee_id": emp, "name": f"Test {emp}", "department": dept,
            "status": status, "end_date": end, "business_group": group}


def acc(account, emp, system="Email", priv="no", login="2026-12-01", sgroup="shared", role="viewer"):
    return {"account": account, "employee_id": emp, "system": system, "role": role,
            "privileged": priv, "last_login": login, "system_group": sgroup}


def test_leaver_with_access_is_high_and_active_user_is_not():
    users = [user("E1", status="leaver", end="2026-10-01"), user("E2")]
    access = [acc("a1", "E1"), acc("a2", "E2")]
    result = review.check_leaver_active(users, access)
    assert [(f[0], f[2]) for f in result] == [("a1", "High")]


def test_orphan_account_flagged_including_blank_id():
    users = [user("E1")]
    access = [acc("ok", "E1"), acc("ghost", "E99"), acc("blank", "")]
    result = review.check_orphan(users, access)
    assert {f[0] for f in result} == {"ghost", "blank"}
    assert all(f[2] == "High" for f in result)


def test_privileged_outside_it_is_medium_and_moved_is_high():
    users = [user("E1", dept="IT"), user("E2", dept="Finance"),
             user("E3", dept="Finance", status="moved")]
    access = [acc("it", "E1", priv="yes"), acc("fin", "E2", priv="yes"),
              acc("mov", "E3", priv="yes")]
    result = {f[0]: f[2] for f in review.check_privileged(users, access)}
    assert result == {"fin": "Medium", "mov": "High"}


def test_cross_group_flags_a_on_b_but_not_shared_or_same_group():
    users = [user("E1", group="A")]
    access = [acc("bad", "E1", system="Ledger-B", sgroup="B"),
              acc("same", "E1", system="ERP-A", sgroup="A"),
              acc("shared", "E1", system="Email", sgroup="shared")]
    result = review.check_cross_group(users, access)
    assert [(f[0], f[2]) for f in result] == [("bad", "Medium")]


def test_dormant_after_90_days_or_never_logged_in():
    access = [acc("fresh", "E1", login="2026-09-12"),   # exactly 90 days: not dormant
              acc("stale", "E1", login="2026-09-11"),   # 91 days: dormant
              acc("never", "E1", login="")]
    result = review.check_dormant([], access, AS_OF)
    assert {f[0] for f in result} == {"stale", "never"}
    assert all(f[2] == "Low" for f in result)


def test_bad_dates_warn_and_do_not_crash(tmp_path, capsys):
    (tmp_path / "u.csv").write_text(
        "employee_id,name,department,status,end_date,business_group\n"
        "E1,Test One,Sales,leaver,not-a-date,A\n")
    (tmp_path / "a.csv").write_text(
        "account,employee_id,system,role,privileged,last_login,system_group\n"
        "acc1,E1,Email,viewer,no,31/12/2026,shared\n")
    out = tmp_path / "f.csv"
    code = review.main(["--users", str(tmp_path / "u.csv"), "--access", str(tmp_path / "a.csv"),
                        "--output", str(out), "--as-of", "2026-12-11"])
    captured = capsys.readouterr()
    assert code == 1                                         # a High finding exists
    assert captured.err.count("warning:") == 2              # one per bad date
    assert "1 finding: 1 High, 0 Medium, 0 Low" in captured.out   # leaver still caught
