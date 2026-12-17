"""Step 4: approved exceptions with an expiry date."""
import csv
from datetime import date
from pathlib import Path

import pytest

import review

ROOT = Path(__file__).resolve().parent.parent
AS_OF = date(2026, 12, 11)
USERS_HDR = "employee_id,name,department,status,end_date,business_group"
ACCESS_HDR = "account,employee_id,system,role,privileged,last_login,system_group"
EXC_HDR = "account,check,reason,approved_by,expires"

F_CROSS = ("acc-1", "cross_group_access", "Medium", "Ann is in group A but can use X")
F_DORMANT = ("acc-2", "dormant_account", "Low", "No login for 120 days")


def exc(account="acc-1", check="cross_group_access", expires="2027-01-31",
        reason="Project work", approved_by="Head of Sales", row=2):
    return {"account": account, "check": check, "reason": reason,
            "approved_by": approved_by, "expires": expires, "_row": row}


# ---------- applying exceptions ----------
def test_a_current_exception_hides_the_finding():
    kept, suppressed, expired, unused = review.apply_exceptions([F_CROSS, F_DORMANT], [exc()], AS_OF)
    assert kept == [F_DORMANT]
    assert [f for f, e in suppressed] == [F_CROSS]
    assert expired == [] and unused == []


def test_an_exception_is_current_up_to_and_including_its_expiry_date():
    on_the_day = review.apply_exceptions([F_CROSS], [exc(expires="2026-12-11")], AS_OF)
    day_after = review.apply_exceptions([F_CROSS], [exc(expires="2026-12-10")], AS_OF)
    assert on_the_day[1] and not on_the_day[0]
    assert day_after[0] and not day_after[1]


def test_an_expired_exception_brings_the_finding_back_with_a_note():
    kept, suppressed, expired, unused = review.apply_exceptions([F_CROSS], [exc(expires="2026-11-30")], AS_OF)
    assert suppressed == [] and len(expired) == 1 and unused == []
    assert kept[0][:3] == F_CROSS[:3]
    assert kept[0][3].endswith("[exception expired 2026-11-30]")


def test_an_exception_matches_one_account_and_one_check_only():
    findings = [F_CROSS, ("acc-1", "dormant_account", "Low", "x"), ("acc-9", "cross_group_access", "Medium", "y")]
    kept, suppressed, _, _ = review.apply_exceptions(findings, [exc("acc-1", "cross_group_access")], AS_OF)
    assert len(suppressed) == 1 and len(kept) == 2


def test_an_exception_that_matches_nothing_is_reported_as_unused():
    _, _, _, unused = review.apply_exceptions([F_DORMANT], [exc("acc-1", "cross_group_access")], AS_OF)
    assert [e["account"] for e in unused] == ["acc-1"]


def test_kept_findings_stay_in_their_original_order():
    findings = [("a", "orphan_account", "High", "1"), F_CROSS, F_DORMANT]
    kept, _, _, _ = review.apply_exceptions(findings, [exc("acc-1", "cross_group_access")], AS_OF)
    assert [f[0] for f in kept] == ["a", "acc-2"]


def test_no_exceptions_changes_nothing():
    kept, suppressed, expired, unused = review.apply_exceptions([F_CROSS], [], AS_OF)
    assert kept == [F_CROSS] and suppressed == expired == unused == []


# ---------- validation ----------
def errors(rows):
    return [i.message for i in review.validate_exceptions(rows) if i.level == "error"]


def test_a_complete_exception_is_valid():
    assert review.validate_exceptions([exc()]) == []


def test_an_empty_exceptions_file_is_valid():
    assert review.validate_exceptions([]) == []


@pytest.mark.parametrize("field", ["account", "check", "reason", "approved_by", "expires"])
def test_every_field_is_required(field):
    assert any(f"missing required field(s): {field}" in m for m in errors([exc(**{field: ""})]))


def test_an_unknown_check_name_is_an_error_so_typos_cannot_do_nothing():
    msgs = errors([exc(check="cross_group_acess")])
    assert any("unknown check 'cross_group_acess'" in m and "cross_group_access" in m for m in msgs)


@pytest.mark.parametrize("bad", ["31/12/2026", "soon", "2026-13-45"])
def test_an_unreadable_expiry_date_is_an_error(bad):
    assert any("unreadable expires" in m for m in errors([exc(expires=bad)]))


def test_a_duplicate_exception_is_an_error():
    msgs = errors([exc(row=2), exc(row=3)])
    assert any("duplicate exception" in m and "row 2" in m for m in msgs)


def test_every_check_name_a_finding_can_have_is_a_known_check():
    names = {f[1] for f in review.run_checks(
        [{"employee_id": "E1", "name": "A", "department": "Sales", "status": "leaver",
          "end_date": "2026-01-01", "business_group": "A"}],
        [{"account": "a1", "employee_id": "E1", "system": "S", "role": "admin", "privileged": "yes",
          "last_login": "2025-01-01", "system_group": "B"},
         {"account": "a2", "employee_id": "NOBODY", "system": "S", "role": "viewer", "privileged": "no",
          "last_login": "", "system_group": "A"}], AS_OF)}
    assert names and names <= set(review.KNOWN_CHECKS)


# ---------- loading and output ----------
def test_loader_lowercases_the_check_name(tmp_path):
    path = tmp_path / "e.csv"
    path.write_text(EXC_HDR + "\nacc-1,Cross_Group_Access,Project,Head,2027-01-31\n")
    assert review.load_exceptions(path)[0]["check"] == "cross_group_access"


def test_loader_rejects_a_file_missing_the_expiry_column(tmp_path):
    path = tmp_path / "e.csv"
    path.write_text("account,check,reason,approved_by\nacc-1,dormant_account,x,y\n")
    with pytest.raises(ValueError, match="expires"):
        review.load_exceptions(path)


def test_suppressed_file_records_the_reason_approver_and_expiry(tmp_path):
    out = tmp_path / "s.csv"
    review.write_suppressed([(F_CROSS, exc())], out)
    rows = list(csv.DictReader(open(out)))
    assert rows[0]["exception_reason"] == "Project work"
    assert rows[0]["approved_by"] == "Head of Sales" and rows[0]["expires"] == "2027-01-31"
    assert rows[0]["severity"] == "Medium"


# ---------- command line ----------
@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("users.csv").write_text(USERS_HDR + "\nE1,Ann,Sales,leaver,2026-10-01,A\n")
    Path("access.csv").write_text(ACCESS_HDR + "\na1,E1,Email,viewer,no,2026-11-01,shared\n")   # one High
    return tmp_path


def run(*extra):
    return review.main(["--users", "users.csv", "--access", "access.csv", "--output", "out.csv",
                        "--as-of", "2026-12-11", *extra])


def write_exceptions(expires="2027-01-31", check="leaver_active", account="a1"):
    Path("exceptions.csv").write_text(
        f"{EXC_HDR}\n{account},{check},Handover in progress,Head of IT,{expires}\n")


def test_without_an_exceptions_file_nothing_changes_and_no_suppressed_file_is_written(folder):
    assert run() == 1
    assert not Path("suppressed.csv").exists()


def test_a_current_exception_stops_the_finding_failing_the_run(folder, capsys):
    write_exceptions()
    assert run() == 0
    out = capsys.readouterr().out
    assert "0 findings: 0 High, 0 Medium, 0 Low" in out
    assert "Exceptions: 1 applied, 0 expired (finding kept), 0 unused" in out
    assert "Head of IT" in Path("suppressed.csv").read_text()
    assert "a1" not in Path("out.csv").read_text()


def test_an_expired_exception_fails_the_run_again_and_says_why(folder, capsys):
    write_exceptions(expires="2026-12-01")
    assert run() == 1
    captured = capsys.readouterr()
    assert "1 expired (finding kept)" in captured.out
    assert "expired on 2026-12-01; the finding is back" in captured.err
    assert "exception expired 2026-12-01" in Path("out.csv").read_text()


def test_an_unused_exception_is_reported_but_not_an_error(folder, capsys):
    write_exceptions(account="nobody")
    assert run() == 1
    captured = capsys.readouterr()
    assert "1 unused" in captured.out and "matches no finding" in captured.err


def test_an_invalid_exceptions_file_exits_2_and_writes_nothing(folder, capsys):
    write_exceptions(check="leaver_actve")
    assert run() == 2
    assert "exceptions.csv row 2" in capsys.readouterr().err
    assert not Path("out.csv").exists()


def test_exceptions_can_be_named_explicitly_and_the_output_moved(folder):
    Path("elsewhere.csv").write_text(f"{EXC_HDR}\na1,leaver_active,Handover,Head of IT,2027-01-31\n")
    assert run("--exceptions", "elsewhere.csv", "--suppressed-output", "hidden.csv") == 0
    assert Path("hidden.csv").exists() and not Path("suppressed.csv").exists()


def test_a_missing_explicit_exceptions_file_exits_2(folder):
    assert run("--exceptions", "nope.csv") == 2


def test_the_sample_data_hides_two_findings_and_shows_one_expired(tmp_path, capsys):
    code = review.main(["--users", str(ROOT / "data" / "users.csv"),
                        "--access", str(ROOT / "data" / "access.csv"),
                        "--config", str(ROOT / "config.json"),
                        "--output", str(tmp_path / "f.csv"),
                        "--suppressed-output", str(tmp_path / "s.csv"),
                        "--as-of", "2026-12-11"])
    out = capsys.readouterr().out
    assert code == 1
    assert "Exceptions: 2 applied, 1 expired (finding kept), 1 unused" in out
    assert len(list(csv.DictReader(open(tmp_path / "s.csv")))) == 2
