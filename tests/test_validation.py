"""Malformed-input and edge-case tests for loading and validating the CSV files."""
import pytest

import review

USERS_HDR = "employee_id,name,department,status,end_date,business_group"
ACCESS_HDR = "account,employee_id,system,role,privileged,last_login,system_group"


def write(path, *lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def user(emp="E1", name="Ann One", dept="Sales", status="active", end="", group="A", row=2):
    return {"employee_id": emp, "name": name, "department": dept, "status": status,
            "end_date": end, "business_group": group, "_row": row}


def acc(account="a1", emp="E1", system="Email", role="viewer", priv="no",
        login="2026-12-01", sgroup="shared", row=2):
    return {"account": account, "employee_id": emp, "system": system, "role": role,
            "privileged": priv, "last_login": login, "system_group": sgroup, "_row": row}


def messages(issues, level):
    return [i.message for i in issues if i.level == level]


# ---------- users file ----------
def test_duplicate_employee_id_is_an_error_naming_the_first_row():
    issues = review.validate_users([user("E1", row=2), user("E2", row=3), user("E1", row=4)])
    errors = messages(issues, "error")
    assert len(errors) == 1
    assert "duplicate employee_id" in errors[0] and "row 2" in errors[0]
    assert issues[0].row == 4


def test_missing_required_fields_are_reported_together():
    issues = review.validate_users([user(name="", dept="")])
    errors = messages(issues, "error")
    assert len(errors) == 1
    assert "name" in errors[0] and "department" in errors[0]


def test_invalid_status_and_group_are_errors():
    issues = review.validate_users([user(status="fired", group="C")])
    text = " ".join(messages(issues, "error"))
    assert "status 'fired'" in text and "business_group 'C'" in text


def test_bad_end_date_is_a_warning_not_an_error():
    issues = review.validate_users([user(status="leaver", end="31/12/2026")])
    assert messages(issues, "error") == []
    assert "unreadable end_date" in messages(issues, "warning")[0]


def test_leaver_or_moved_without_end_date_is_a_warning():
    issues = review.validate_users([user("E1", status="leaver"), user("E2", status="moved")])
    assert len(messages(issues, "warning")) == 2
    assert messages(issues, "error") == []


def test_empty_hr_list_is_an_error_because_everything_would_be_an_orphan():
    issues = review.validate_users([])
    assert issues[0].level == "error" and "no data rows" in issues[0].message


# ---------- access file ----------
def test_duplicate_account_is_an_error():
    issues = review.validate_access([acc("a1", row=2), acc("a1", row=5)])
    assert "duplicate account" in messages(issues, "error")[0]


def test_blank_employee_id_in_access_is_not_a_validation_error():
    # a blank ID is exactly what the orphan check exists to find
    assert review.validate_access([acc(emp="")]) == []


def test_invalid_privileged_and_system_group_are_errors():
    issues = review.validate_access([acc(priv="maybe", sgroup="Z")])
    text = " ".join(messages(issues, "error"))
    assert "privileged 'maybe'" in text and "system_group 'Z'" in text


def test_bad_last_login_is_a_warning():
    issues = review.validate_access([acc(login="yesterday")])
    assert messages(issues, "error") == []
    assert "dormant check skipped" in messages(issues, "warning")[0]


def test_empty_access_list_is_only_a_warning():
    issues = review.validate_access([])
    assert issues[0].level == "warning"


# ---------- loading ----------
def test_loader_accepts_excel_bom_and_padded_headers(tmp_path):
    path = tmp_path / "u.csv"
    path.write_bytes(("\ufeff employee_id , name,department,status,end_date,business_group\n"
                      "E1,Ann,Sales,active,,A\n").encode("utf-8"))
    rows = review.load_users(path)
    assert rows[0]["employee_id"] == "E1"


def test_loader_normalises_case(tmp_path):
    u = write(tmp_path / "u.csv", USERS_HDR, "E1,Ann,Sales,Leaver,2026-10-01,b")
    a = write(tmp_path / "a.csv", ACCESS_HDR, "a1,E1,Email,viewer,YES,2026-12-01,SHARED")
    assert review.load_users(u)[0]["status"] == "leaver"
    assert review.load_users(u)[0]["business_group"] == "B"
    row = review.load_access(a)[0]
    assert row["privileged"] == "yes" and row["system_group"] == "shared"


def test_loader_reports_physical_line_numbers_across_blank_lines(tmp_path):
    u = write(tmp_path / "u.csv", USERS_HDR,
              "E1,Ann,Sales,active,,A",
              "",
              "E1,Ann again,Sales,active,,A")
    issues = review.validate_users(review.load_users(u))
    assert issues[0].row == 4           # line 4 of the file, blank line counted


def test_row_with_too_many_values_is_an_error_not_a_crash(tmp_path):
    u = write(tmp_path / "u.csv", USERS_HDR, "E1,Ann,Sales,active,,A,surprise")
    issues = review.validate_users(review.load_users(u))
    assert "more values than header columns" in messages(issues, "error")[0]


def test_row_with_too_few_values_is_a_missing_field_error(tmp_path):
    u = write(tmp_path / "u.csv", USERS_HDR, "E1,Ann,Sales")
    issues = review.validate_users(review.load_users(u))
    assert "missing required field(s)" in messages(issues, "error")[0]


def test_missing_column_header_raises_a_clear_error(tmp_path):
    u = write(tmp_path / "u.csv", "employee_id,name", "E1,Ann")
    with pytest.raises(ValueError, match="missing column"):
        review.load_users(u)
