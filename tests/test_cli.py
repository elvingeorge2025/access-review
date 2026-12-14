"""End-to-end tests: exit codes, validation failures, strict mode and the sample data."""
from pathlib import Path

import pytest

import review

ROOT = Path(__file__).resolve().parent.parent
USERS_HDR = "employee_id,name,department,status,end_date,business_group"
ACCESS_HDR = "account,employee_id,system,role,privileged,last_login,system_group"

ANN = "E1,Ann One,Sales,active,,A"
BOB_LEAVER = "E2,Bob Two,Sales,leaver,2026-10-01,A"
CLEAN = "a1,E1,Email,viewer,no,2026-12-01,shared"
LEAVER_ACCESS = "a2,E2,Email,viewer,no,2026-11-01,shared"          # High
ADMIN_ACCESS = "a3,E1,ERP-A,admin,yes,2026-12-01,A"                # Medium only
DORMANT = "a4,E1,Intranet,viewer,no,2026-05-01,shared"             # Low only


@pytest.fixture(autouse=True)
def in_empty_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)   # so no stray config.json or findings.csv is picked up


def run(users, access, *extra):
    from pathlib import Path as P
    P("u.csv").write_text("\n".join([USERS_HDR] + users) + "\n")
    P("a.csv").write_text("\n".join([ACCESS_HDR] + access) + "\n")
    return review.main(["--users", "u.csv", "--access", "a.csv", "--output", "out.csv",
                        "--as-of", "2026-12-11", *extra])


def test_clean_data_exits_0(capsys):
    assert run([ANN], [CLEAN]) == 0
    assert "0 findings: 0 High, 0 Medium, 0 Low" in capsys.readouterr().out


def test_high_finding_exits_1_and_still_writes_the_csv():
    assert run([ANN, BOB_LEAVER], [CLEAN, LEAVER_ACCESS]) == 1
    assert "leaver_active" in Path("out.csv").read_text()


def test_fail_on_never_always_exits_0():
    assert run([ANN, BOB_LEAVER], [CLEAN, LEAVER_ACCESS], "--fail-on", "never") == 0


@pytest.mark.parametrize("access_row, fail_on, expected", [
    (ADMIN_ACCESS, "high", 0),      # Medium-only data does not trip the default
    (ADMIN_ACCESS, "medium", 1),
    (DORMANT, "medium", 0),         # Low-only data does not trip --fail-on medium
    (DORMANT, "low", 1),
])
def test_fail_on_threshold(access_row, fail_on, expected):
    assert run([ANN], [CLEAN, access_row], "--fail-on", fail_on) == expected


def test_validation_error_exits_2_and_writes_nothing(capsys):
    code = run([ANN, ANN], [CLEAN])                       # duplicate employee ID
    err = capsys.readouterr().err
    assert code == 2
    assert "duplicate employee_id" in err and "row 3" in err
    assert "Review not run" in err
    assert not Path("out.csv").exists()


def test_all_problems_are_listed_not_just_the_first(capsys):
    code = run([ANN, ANN, "E3,,Sales,active,,A"], [CLEAN])
    err = capsys.readouterr().err
    assert code == 2
    assert err.count("error:") == 2


def test_warning_alone_does_not_stop_the_review(capsys):
    code = run([ANN], [CLEAN, "a9,E1,VPN,viewer,no,31/12/2026,shared"])
    captured = capsys.readouterr()
    assert code == 0
    assert "warning:" in captured.err and "1 input warning" in captured.out


def test_strict_turns_warnings_into_errors():
    assert run([ANN], [CLEAN, "a9,E1,VPN,viewer,no,31/12/2026,shared"], "--strict") == 2


def test_missing_input_file_exits_2(capsys):
    code = review.main(["--users", "nope.csv", "--access", "nope2.csv"])
    assert code == 2 and "error:" in capsys.readouterr().err


def test_missing_explicit_config_exits_2():
    assert run([ANN], [CLEAN], "--config", "does-not-exist.json") == 2


def test_bad_date_argument_exits_2():
    with pytest.raises(SystemExit) as exc:
        review.main(["--as-of", "31/12/2026"])
    assert exc.value.code == 2


def test_config_file_is_used(tmp_path):
    Path("policy.json").write_text('{"dormant_days": 30}')
    # 2026-10-27 is 45 days before the review date: dormant only under the 30-day policy
    row = "a5,E1,Intranet,viewer,no,2026-10-27,shared"
    assert run([ANN], [CLEAN, row], "--fail-on", "low") == 0
    assert run([ANN], [CLEAN, row], "--fail-on", "low", "--config", "policy.json") == 1


def test_sample_data_gives_the_documented_result(capsys):
    """The README promises 24 findings (9 High, 8 Medium, 7 Low) and a clean input."""
    code = review.main(["--users", str(ROOT / "data" / "users.csv"),
                        "--access", str(ROOT / "data" / "access.csv"),
                        "--config", str(ROOT / "config.json"),
                        "--output", "out.csv", "--as-of", "2026-12-11"])
    captured = capsys.readouterr()
    assert code == 1
    assert "24 findings: 9 High, 8 Medium, 7 Low" in captured.out
    assert "warning:" not in captured.err and "error:" not in captured.err
