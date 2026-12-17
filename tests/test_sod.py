"""Step 3: segregation of duties."""
import json
from pathlib import Path

import pytest

import review

USERS_HDR = "employee_id,name,department,status,end_date,business_group"
ACCESS_HDR = "account,employee_id,system,role,privileged,last_login,system_group"

REQUEST_APPROVE = {"name": "request_and_approve", "roles": ["requester", "approver"],
                   "same_system": True, "severity": "High"}


def user(emp="E1", status="active", end=""):
    return {"employee_id": emp, "name": "Ann", "department": "Sales", "status": status,
            "end_date": end, "business_group": "A"}


def acc(account, role, emp="E1", system="ERP-A", status="enabled"):
    return {"account": account, "employee_id": emp, "system": system, "role": role,
            "privileged": "no", "last_login": "2026-12-01", "system_group": "A",
            "account_status": status}


def cfg(*rules):
    return {"sod_rules": list(rules)}


# ---------- the rule itself ----------
def test_two_conflicting_roles_on_one_system_are_flagged():
    access = [acc("a-req", "requester"), acc("a-apv", "approver")]
    result = review.check_sod([user()], access, cfg(REQUEST_APPROVE))
    assert len(result) == 1
    account, check, severity, reason = result[0]
    assert (account, check, severity) == ("a-apv", "sod_conflict", "High")   # first account alphabetically
    assert "a-req" in reason and "a-apv" in reason and "[request_and_approve]" in reason


def test_one_role_alone_is_fine():
    assert review.check_sod([user()], [acc("a1", "approver")], cfg(REQUEST_APPROVE)) == []


def test_same_system_rule_ignores_roles_on_different_systems():
    access = [acc("a1", "requester", system="ERP-A"), acc("a2", "approver", system="CRM-A")]
    assert review.check_sod([user()], access, cfg(REQUEST_APPROVE)) == []


def test_any_system_rule_catches_roles_on_different_systems():
    rule = dict(REQUEST_APPROVE, same_system=False)
    access = [acc("a1", "requester", system="ERP-A"), acc("a2", "approver", system="CRM-A")]
    result = review.check_sod([user()], access, cfg(rule))
    assert len(result) == 1 and "across systems" in result[0][3]


def test_roles_match_regardless_of_case_or_row_order():
    access = [acc("a1", "APPROVER"), acc("a2", "Requester")]
    assert len(review.check_sod([user()], access, cfg(REQUEST_APPROVE))) == 1


def test_different_people_do_not_conflict():
    access = [acc("a1", "requester", emp="E1"), acc("a2", "approver", emp="E2")]
    users = [user("E1"), user("E2")]
    assert review.check_sod(users, access, cfg(REQUEST_APPROVE)) == []


def test_a_rule_with_three_roles_needs_all_three():
    rule = {"name": "three", "roles": ["requester", "approver", "payer"],
            "same_system": True, "severity": "High"}
    two = [acc("a1", "requester"), acc("a2", "approver")]
    three = two + [acc("a3", "payer")]
    assert review.check_sod([user()], two, cfg(rule)) == []
    assert len(review.check_sod([user()], three, cfg(rule))) == 1


def test_each_rule_and_each_system_gives_its_own_finding():
    access = [acc("a1", "requester", system="ERP-A"), acc("a2", "approver", system="ERP-A"),
              acc("b1", "requester", system="CRM-A"), acc("b2", "approver", system="CRM-A")]
    assert len(review.check_sod([user()], access, cfg(REQUEST_APPROVE))) == 2


def test_severity_comes_from_the_rule():
    rule = dict(REQUEST_APPROVE, severity="Low")
    access = [acc("a1", "requester"), acc("a2", "approver")]
    assert review.check_sod([user()], access, cfg(rule))[0][2] == "Low"


# ---------- who counts ----------
def test_a_disabled_account_does_not_count():
    access = [acc("a1", "requester"), acc("a2", "approver", status="disabled")]
    assert review.check_sod([user()], access, cfg(REQUEST_APPROVE)) == []


def test_leavers_and_orphans_are_left_to_their_own_checks():
    access = [acc("a1", "requester", emp="E1"), acc("a2", "approver", emp="E1"),
              acc("b1", "requester", emp=""), acc("b2", "approver", emp="")]
    assert review.check_sod([user("E1", status="leaver", end="2026-10-01")], access,
                            cfg(REQUEST_APPROVE)) == []


def test_a_moved_person_still_counts():
    access = [acc("a1", "requester"), acc("a2", "approver")]
    assert len(review.check_sod([user(status="moved", end="2026-10-01")], access,
                                cfg(REQUEST_APPROVE))) == 1


# ---------- defaults and switching it off ----------
def test_default_rules_cover_request_admin_and_edit_with_approve():
    names = [r["name"] for r in review.DEFAULT_CONFIG["sod_rules"]]
    assert names == ["request_and_approve", "admin_and_approve", "edit_and_approve"]


def test_defaults_are_used_when_no_config_is_given():
    access = [acc("a1", "admin"), acc("a2", "approver")]
    result = review.check_sod([user()], access)
    assert result[0][2] == "High" and "[admin_and_approve]" in result[0][3]


def test_empty_rule_list_turns_the_check_off():
    access = [acc("a1", "requester"), acc("a2", "approver")]
    assert review.check_sod([user()], access, cfg()) == []


def test_run_checks_includes_sod_findings():
    access = [acc("a1", "requester"), acc("a2", "approver")]
    findings = review.run_checks([user()], access, review.parse_date("2026-12-11"))
    assert [f[1] for f in findings] == ["sod_conflict"]


# ---------- config validation ----------
def write(tmp_path, data):
    path = tmp_path / "c.json"
    path.write_text(json.dumps(data))
    return path


def test_rules_are_cleaned_and_defaults_applied(tmp_path):
    rule = {"name": " r1 ", "roles": [" Requester ", "APPROVER"]}
    loaded = review.load_config(write(tmp_path, {"sod_rules": [rule]}))["sod_rules"]
    assert loaded == [{"name": "r1", "roles": ["requester", "approver"],
                       "same_system": True, "severity": "Medium"}]


def test_severity_in_config_is_case_insensitive(tmp_path):
    rule = {"name": "r", "roles": ["a", "b"], "severity": "high"}
    assert review.load_config(write(tmp_path, {"sod_rules": [rule]}))["sod_rules"][0]["severity"] == "High"


@pytest.mark.parametrize("bad, message", [
    ("not a list", "must be a list"),
    ([5], "must be an object"),
    ([{"name": "r", "roles": ["a", "b"], "colour": "red"}], "unknown field"),
    ([{"roles": ["a", "b"]}], "name must be"),
    ([{"name": "r"}], "roles must be a list"),
    ([{"name": "r", "roles": "a,b"}], "roles must be a list"),
    ([{"name": "r", "roles": ["a"]}], "at least two different"),
    ([{"name": "r", "roles": ["a", "A"]}], "at least two different"),
    ([{"name": "r", "roles": ["a", "b"], "same_system": "yes"}], "same_system must be"),
    ([{"name": "r", "roles": ["a", "b"], "severity": "Critical"}], "severity must be"),
    ([{"name": "r", "roles": ["a", "b"]}, {"name": "r", "roles": ["c", "d"]}], "duplicate rule name"),
])
def test_bad_rules_are_rejected_with_a_clear_message(tmp_path, bad, message):
    with pytest.raises(ValueError, match=message):
        review.load_config(write(tmp_path, {"sod_rules": bad}))


def test_the_committed_config_json_still_matches_the_defaults():
    root = Path(__file__).resolve().parent.parent
    assert review.load_config(root / "config.json") == review.DEFAULT_CONFIG


# ---------- end to end ----------
def test_a_conflict_fails_the_run_until_the_rules_are_switched_off(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("u.csv").write_text(USERS_HDR + "\nE1,Ann,Sales,active,,A\n")
    Path("a.csv").write_text(ACCESS_HDR + "\n"
                             "a1,E1,ERP-A,requester,no,2026-12-01,A\n"
                             "a2,E1,ERP-A,approver,no,2026-12-01,A\n")
    Path("off.json").write_text('{"sod_rules": []}')
    base = ["--users", "u.csv", "--access", "a.csv", "--output", "o.csv", "--as-of", "2026-12-11"]
    assert review.main(base) == 1
    assert review.main(base + ["--config", "off.json"]) == 0
