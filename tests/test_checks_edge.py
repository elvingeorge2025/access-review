"""Edge cases for the five checks themselves."""
from datetime import date

import review

AS_OF = date(2026, 12, 11)


def user(emp="E1", status="active", end="", dept="Sales", group="A"):
    return {"employee_id": emp, "name": "Ann", "department": dept, "status": status,
            "end_date": end, "business_group": group}


def acc(account="a1", emp="E1", system="Email", priv="no", login="2026-12-01", sgroup="shared"):
    return {"account": account, "employee_id": emp, "system": system, "role": "viewer",
            "privileged": priv, "last_login": login, "system_group": sgroup}


def test_leaver_login_before_departure_is_not_called_out():
    users = [user(status="leaver", end="2026-10-01")]
    reason = review.check_leaver_active(users, [acc(login="2026-09-01")])[0][3]
    assert "after leaving" not in reason


def test_leaver_login_after_departure_is_called_out():
    users = [user(status="leaver", end="2026-10-01")]
    reason = review.check_leaver_active(users, [acc(login="2026-11-01")])[0][3]
    assert "after leaving" in reason


def test_leaver_with_blank_end_date_still_flagged():
    reason = review.check_leaver_active([user(status="leaver")], [acc()])[0][3]
    assert "unknown date" in reason


def test_login_in_the_future_is_not_dormant():
    assert review.check_dormant([], [acc(login="2027-01-15")], AS_OF) == []


def test_privileged_check_skips_leavers_and_orphans():
    users = [user("E1", status="leaver", end="2026-10-01")]
    access = [acc("a1", "E1", priv="yes"), acc("a2", "NOBODY", priv="yes")]
    assert review.check_privileged(users, access) == []


def test_every_finding_has_four_parts_and_a_known_severity():
    users = [user("E1", status="leaver", end="2026-10-01")]
    access = [acc("a1", "E1", priv="yes", login="2026-01-01"), acc("a2", "NOBODY")]
    findings = review.run_checks(users, access, AS_OF)
    assert findings
    for f in findings:
        assert len(f) == 4 and f[2] in review.SEVERITY_ORDER
