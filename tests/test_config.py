"""Tests for the policy file (config.json) and for checks that use it."""
import json
from datetime import date
from pathlib import Path

import pytest

import review

ROOT = Path(__file__).resolve().parent.parent
AS_OF = date(2026, 12, 11)


def write_config(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return path


def acc(account="a1", emp="E1", priv="no", login="2026-12-01"):
    return {"account": account, "employee_id": emp, "system": "ERP-A", "role": "admin",
            "privileged": priv, "last_login": login, "system_group": "A"}


def user(emp="E1", dept="Finance"):
    return {"employee_id": emp, "name": "Ann", "department": dept, "status": "active",
            "end_date": "", "business_group": "A"}


def test_no_config_file_gives_the_built_in_policy():
    assert review.load_config(None) == review.DEFAULT_CONFIG


def test_the_committed_config_json_matches_the_defaults():
    assert review.load_config(ROOT / "config.json") == review.DEFAULT_CONFIG


def test_partial_config_overrides_only_what_it_names(tmp_path):
    cfg = review.load_config(write_config(tmp_path, {"dormant_days": 30}))
    assert cfg["dormant_days"] == 30
    assert cfg["privileged_departments"] == ["IT", "Security"]


@pytest.mark.parametrize("content, message", [
    ('{"dormant_day": 30}', "unknown setting"),
    ('{"dormant_days": "90"}', "dormant_days must be"),
    ('{"dormant_days": 0}', "dormant_days must be"),
    ('{"dormant_days": true}', "dormant_days must be"),
    ('{"privileged_departments": "IT"}', "privileged_departments must be"),
    ('{"privileged_departments": ["IT", ""]}', "privileged_departments must be"),
    ('[1, 2]', "expected a JSON object"),
    ('{not json', "not valid JSON"),
])
def test_bad_config_is_rejected_with_a_clear_message(tmp_path, content, message):
    with pytest.raises(ValueError, match=message):
        review.load_config(write_config(tmp_path, content))


def test_dormant_days_setting_changes_the_result():
    access = [acc(login="2026-10-27")]                       # 45 days before AS_OF
    assert review.check_dormant([], access, AS_OF) == []      # default 90 days: fine
    strict = {"dormant_days": 30, "privileged_departments": []}
    assert len(review.check_dormant([], access, AS_OF, strict)) == 1


def test_privileged_departments_setting_changes_the_result():
    users, access = [user(dept="Finance")], [acc(priv="yes")]
    assert len(review.check_privileged(users, access)) == 1   # Finance flagged by default
    widened = {"dormant_days": 90, "privileged_departments": ["IT", "Finance"]}
    assert review.check_privileged(users, access, widened) == []


def test_department_matching_ignores_case():
    users, access = [user(dept="it")], [acc(priv="yes")]
    assert review.check_privileged(users, access) == []


def test_an_empty_privileged_list_flags_everyone_with_admin():
    users, access = [user(dept="IT")], [acc(priv="yes")]
    nobody = {"dormant_days": 90, "privileged_departments": []}
    assert len(review.check_privileged(users, access, nobody)) == 1
