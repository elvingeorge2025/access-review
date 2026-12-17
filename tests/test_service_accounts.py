"""Step 2: the service-account inventory."""
from pathlib import Path

import pytest

import review

USERS_HDR = "employee_id,name,department,status,end_date,business_group"
ACCESS_HDR = "account,employee_id,system,role,privileged,last_login,system_group"
SERVICE_HDR = "account,owner_employee_id,purpose"


def user(emp="E1", name="Ann", status="active", end=""):
    return {"employee_id": emp, "name": name, "department": "IT", "status": status,
            "end_date": end, "business_group": "A"}


def acc(account="svc-a", emp="", status="enabled"):
    return {"account": account, "employee_id": emp, "system": "ERP-A", "role": "admin",
            "privileged": "yes", "last_login": "2026-12-01", "system_group": "A",
            "account_status": status}


def svc(account="svc-a", owner="E1", purpose="Nightly job", row=2):
    return {"account": account, "owner_employee_id": owner, "purpose": purpose, "_row": row}


# ---------- orphan check ----------
def test_listed_service_account_is_not_an_orphan():
    assert review.check_orphan([user()], [acc("svc-a")], [svc("svc-a")]) == []


def test_unlisted_service_account_is_still_an_orphan():
    result = review.check_orphan([user()], [acc("svc-other")], [svc("svc-a")])
    assert [f[0] for f in result] == ["svc-other"]


def test_without_an_inventory_every_blank_id_is_an_orphan():
    assert len(review.check_orphan([user()], [acc("svc-a")])) == 1


# ---------- owner check ----------
def test_owner_who_left_is_high():
    users = [user("E1", "Aiden Hale", status="leaver", end="2026-08-23")]
    result = review.check_service_account_owners(users, [acc()], [svc(owner="E1")])
    assert [(f[0], f[1], f[2]) for f in result] == [("svc-a", "service_account_owner", "High")]
    assert "Aiden Hale left on 2026-08-23" in result[0][3]


def test_owner_missing_from_hr_is_high():
    result = review.check_service_account_owners([user()], [acc()], [svc(owner="E999")])
    assert result[0][2] == "High" and "not in the HR list" in result[0][3]


@pytest.mark.parametrize("status", ["active", "moved"])
def test_active_or_moved_owner_is_fine(status):
    users = [user("E1", status=status)]
    assert review.check_service_account_owners(users, [acc()], [svc(owner="E1")]) == []


def test_disabled_service_account_is_not_checked():
    users = [user("E1", status="leaver", end="2026-08-23")]
    assert review.check_service_account_owners(users, [acc(status="disabled")], [svc(owner="E1")]) == []


def test_inventory_entry_with_no_matching_account_gives_no_finding():
    assert review.check_service_account_owners([user()], [acc("other")], [svc("svc-a", owner="E999")]) == []


def test_no_inventory_means_no_owner_findings():
    assert review.check_service_account_owners([user()], [acc()], None) == []


def test_run_checks_includes_both_service_account_results():
    users = [user("E1", status="leaver", end="2026-08-23")]
    access = [acc("svc-a"), acc("svc-b")]
    findings = review.run_checks(users, access, review.parse_date("2026-12-11"),
                                 service_accounts=[svc("svc-a", owner="E1")])
    kinds = sorted((f[0], f[1]) for f in findings if f[1] in ("orphan_account", "service_account_owner"))
    assert kinds == [("svc-a", "service_account_owner"), ("svc-b", "orphan_account")]


# ---------- validation ----------
def test_stale_inventory_entry_is_a_warning():
    issues = review.validate_service_accounts([svc("gone")], [acc("svc-a")])
    assert [i.level for i in issues] == ["warning"] and "stale" in issues[0].message


def test_missing_owner_and_duplicates_are_errors():
    rows = [svc("a", owner="", row=2), svc("b", row=3), svc("b", row=4)]
    issues = review.validate_service_accounts(rows, [acc("a"), acc("b")])
    errors = [i.message for i in issues if i.level == "error"]
    assert any("missing required field(s): owner_employee_id" in m for m in errors)
    assert any("duplicate account" in m and "row 3" in m for m in errors)


def test_loader_reads_the_inventory(tmp_path):
    path = tmp_path / "s.csv"
    path.write_text(SERVICE_HDR + "\nsvc-a,E1,Nightly job\n")
    assert review.load_service_accounts(path)[0]["owner_employee_id"] == "E1"


def test_inventory_with_a_missing_column_is_rejected(tmp_path):
    path = tmp_path / "s.csv"
    path.write_text("account,purpose\nsvc-a,Nightly job\n")
    with pytest.raises(ValueError, match="missing column"):
        review.load_service_accounts(path)


# ---------- command line ----------
@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("users.csv").write_text(USERS_HDR + "\nE1,Ann,IT,active,,A\n")
    Path("access.csv").write_text(ACCESS_HDR + "\nsvc-a,,ERP-A,admin,yes,2026-12-01,A\n")
    return tmp_path


def run(*extra):
    return review.main(["--users", "users.csv", "--access", "access.csv", "--output", "out.csv",
                        "--as-of", "2026-12-11", *extra])


def test_without_an_inventory_the_service_account_is_an_orphan(folder):
    assert run() == 1


def test_inventory_next_to_the_users_file_is_found_automatically(folder):
    Path("service_accounts.csv").write_text(SERVICE_HDR + "\nsvc-a,E1,Nightly job\n")
    assert run() == 0


def test_inventory_can_be_named_explicitly(folder):
    Path("elsewhere.csv").write_text(SERVICE_HDR + "\nsvc-a,E1,Nightly job\n")
    assert run("--service-accounts", "elsewhere.csv") == 0


def test_missing_explicit_inventory_exits_2(folder):
    assert run("--service-accounts", "nope.csv") == 2


def test_invalid_inventory_exits_2_and_names_the_file(folder, capsys):
    Path("service_accounts.csv").write_text(SERVICE_HDR + "\nsvc-a,,Nightly job\n")
    assert run() == 2
    assert "service_accounts.csv row 2" in capsys.readouterr().err


def test_stale_inventory_entry_warns_but_runs_and_strict_stops_it(folder, capsys):
    Path("service_accounts.csv").write_text(SERVICE_HDR + "\nsvc-a,E1,Nightly job\nsvc-gone,E1,Old\n")
    assert run() == 0
    assert "stale inventory entry" in capsys.readouterr().err
    assert run("--strict") == 2
