"""Optional web interface for access-review (Streamlit).

Run from the repo root:
    pip install -r requirements.txt
    streamlit run src/app.py

It reuses the loading, validation, checks and exceptions in review.py, so the
web page and the command-line tool always give the same results. Synthetic
data only; not production software.
"""
import sys
import tempfile
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # so "import review" always works

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

import review  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CONFIG_PATH = ROOT / "config.json"
SAMPLE_DATE = date(2026, 12, 11)   # the date the sample data was built around
SEVERITIES = ["High", "Medium", "Low"]
COLOURS = {"High": "rgba(220, 53, 69, 0.40)",
           "Medium": "rgba(255, 193, 7, 0.40)",
           "Low": "rgba(25, 135, 84, 0.35)"}
CHECK_LABELS = {
    "leaver_active": "Leaver with enabled access",
    "leaver_disabled_cleanup": "Disabled leaver account not deleted",
    "orphan_account": "Orphan account",
    "service_account_owner": "Service account without an owner",
    "privileged_wrong_person": "Privileged access, wrong person",
    "sod_conflict": "Segregation of duties conflict",
    "cross_group_access": "Cross-group access",
    "dormant_account": "Dormant account",
}

st.set_page_config(page_title="Access Review", page_icon="🔐", layout="wide")


def load_uploaded(upload, loader):
    """Save an uploaded file to a temporary folder and read it with a review.py loader."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "upload.csv"
        path.write_bytes(upload.getvalue())
        try:
            return loader(path)
        except ValueError as e:
            raise ValueError(str(e).replace(str(path), upload.name)) from None


def colour_severity(column):
    return [f"background-color: {COLOURS.get(v, '')}" for v in column]


def bullet_list(issues):
    return "\n".join(f"- {review.format_issue(i)}" for i in issues)


# ---------- header ----------
st.title("🔐 Access Review")
st.caption("Compares an HR list with an access list and flags leftover or risky access. "
           "Synthetic data only. A rule-based first pass: a person should validate findings "
           "before any access is removed.")

try:
    base_config = review.load_config(CONFIG_PATH if CONFIG_PATH.is_file() else None)
except (OSError, ValueError) as e:
    st.error(f"Could not read the policy file: {e}")
    st.stop()

# ---------- sidebar: data ----------
with st.sidebar:
    st.header("Data")
    source = st.radio("Source", ["Sample data (synthetic)", "Upload my own CSVs"], key="source")
    use_sample = source.startswith("Sample")
    users_up = access_up = sa_up = ex_up = None
    if not use_sample:
        users_up = st.file_uploader("users.csv (HR list)", type="csv")
        access_up = st.file_uploader("access.csv (access list)", type="csv")
        sa_up = st.file_uploader("service_accounts.csv (optional)", type="csv")
        ex_up = st.file_uploader("exceptions.csv (optional)", type="csv")
        st.caption("Files are processed in this session only. Do not upload real "
                   "employee data to a public demo.")
    as_of = st.date_input("Review date", value=SAMPLE_DATE if use_sample else date.today(),
                          key="as_of",
                          help="Dormancy, clean-up and exception expiry are measured against "
                               "this date. The sample data was built around 2026-12-11.")

# ---------- load ----------
try:
    if use_sample:
        names = ["users.csv", "access.csv", "service_accounts.csv", "exceptions.csv"]
        users = review.load_users(DATA_DIR / "users.csv")
        access = review.load_access(DATA_DIR / "access.csv")
        sa_file, ex_file = DATA_DIR / "service_accounts.csv", DATA_DIR / "exceptions.csv"
        service_accounts = review.load_service_accounts(sa_file) if sa_file.is_file() else None
        exceptions = review.load_exceptions(ex_file) if ex_file.is_file() else None
    else:
        if not (users_up and access_up):
            st.info("Upload the HR list and the access list in the sidebar to run the review. "
                    "The service-account inventory and exceptions are optional.")
            st.stop()
        names = [users_up.name, access_up.name, sa_up.name if sa_up else "", ex_up.name if ex_up else ""]
        users = load_uploaded(users_up, review.load_users)
        access = load_uploaded(access_up, review.load_access)
        service_accounts = load_uploaded(sa_up, review.load_service_accounts) if sa_up else None
        exceptions = load_uploaded(ex_up, review.load_exceptions) if ex_up else None
except (OSError, ValueError) as e:
    st.error(f"Could not read the data: {e}")
    st.stop()

# ---------- validate ----------
issues = review.validate(users, access, names[0], names[1])
if service_accounts is not None:
    issues += review.validate_service_accounts(service_accounts, access, names[2])
if exceptions is not None:
    issues += review.validate_exceptions(exceptions, names[3])
errors = [i for i in issues if i.level == "error"]
warns = [i for i in issues if i.level == "warning"]
if errors:
    st.error(f"The review was not run: {len(errors)} error(s) in the input files. "
             f"Fix them and upload again.\n\n{bullet_list(errors)}")
    st.stop()
if warns:
    st.warning(f"{len(warns)} input warning(s). The review ran, ignoring these values:\n\n"
               f"{bullet_list(warns)}")

# ---------- sidebar: policy ----------
with st.sidebar:
    st.header("Policy")
    dormant_days = st.number_input("Dormant after (days)", min_value=1, step=1,
                                   value=base_config["dormant_days"], key="dormant_days")
    retention_days = st.number_input("Keep a leaver's disabled account (days)", min_value=0, step=1,
                                     value=base_config["disabled_retention_days"], key="retention_days")
    dept_options = sorted({u["department"] for u in users} | set(base_config["privileged_departments"]))
    priv_depts = st.multiselect("Departments allowed admin rights", dept_options,
                                default=base_config["privileged_departments"], key="priv_depts")
    st.caption(f"Defaults come from config.json. {len(base_config['sod_rules'])} segregation-of-duties "
               "rule(s) come from there too.")
config = dict(base_config, dormant_days=int(dormant_days),
              disabled_retention_days=int(retention_days), privileged_departments=priv_depts)

# ---------- run the review ----------
findings = review.run_checks(users, access, as_of, config, service_accounts)
suppressed, expired, unused = [], [], []
if exceptions is not None:
    findings, suppressed, expired, unused = review.apply_exceptions(findings, exceptions, as_of)
df = pd.DataFrame(findings, columns=["account", "check", "severity", "reason"])

if exceptions is not None:
    st.caption(f"Exceptions: {len(suppressed)} finding(s) hidden by a current exception, "
               f"{len(expired)} expired (finding kept), {len(unused)} matching nothing.")

if df.empty:
    st.success(f"No findings across {len(access)} access records.")
    st.stop()

# ---------- summary cards ----------
counts = df["severity"].value_counts()
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Findings", len(df))
c2.metric("High", int(counts.get("High", 0)))
c3.metric("Medium", int(counts.get("Medium", 0)))
c4.metric("Low", int(counts.get("Low", 0)))
c5.metric("Accounts affected", f"{df['account'].nunique()} of {len(access)}")

# ---------- filters ----------
f1, f2, f3 = st.columns([1, 1.4, 1.6])
sev_pick = f1.multiselect("Severity", SEVERITIES, default=SEVERITIES, key="sev")
# Fixed list, not taken from the findings: if the options changed with the policy,
# Streamlit would drop a ticked check and silently hide its findings.
check_options = list(CHECK_LABELS)
check_pick = f2.multiselect("Check", check_options, default=check_options, key="chk",
                            format_func=lambda c: CHECK_LABELS.get(c, c))
search = f3.text_input("Search account or reason", key="q")

view = df[df["severity"].isin(sev_pick) & df["check"].isin(check_pick)]
if search:
    hit = (view["account"].str.contains(search, case=False, regex=False)
           | view["reason"].str.contains(search, case=False, regex=False))
    view = view[hit]

# ---------- results ----------
left, right = st.columns([2.4, 1])
with left:
    shown = f"{len(view)}" if len(view) == len(df) else f"{len(view)} of {len(df)} shown"
    st.subheader(f"Findings ({shown})")
    if view.empty:
        st.info("No findings match these filters.")
    else:
        st.dataframe(view.style.apply(colour_severity, subset=["severity"]),
                     hide_index=True)
        st.download_button("Download these results (CSV)",
                           data=view.to_csv(index=False),
                           file_name="findings.csv", mime="text/csv")
with right:
    st.subheader("By check")
    by_check = view["check"].map(lambda c: CHECK_LABELS.get(c, c)).value_counts()
    if not by_check.empty:
        st.bar_chart(by_check)

if suppressed:
    with st.expander(f"Hidden by approved exceptions ({len(suppressed)})"):
        st.dataframe(pd.DataFrame(
            [list(f) + [e["reason"], e["approved_by"], e["expires"]] for f, e in suppressed],
            columns=["account", "check", "severity", "reason",
                     "exception reason", "approved by", "expires"]), hide_index=True)

with st.expander("What do the checks mean?"):
    st.markdown(
        "| Check | Severity | Rule |\n|---|---|---|\n"
        "| Leaver with enabled access | High | HR says they left, but the account is still enabled |\n"
        "| Disabled leaver account not deleted | Low | Disabled, but still there after the retention period |\n"
        "| Orphan account | High (Low if disabled) | No matching employee, and not a listed service account |\n"
        "| Service account without an owner | High | The listed owner has left or is not in HR |\n"
        "| Privileged access, wrong person | Medium / High | Admin rights outside the allowed departments (High if the person moved) |\n"
        "| Segregation of duties conflict | per rule | One person holds a conflicting pair of roles |\n"
        "| Cross-group access | Medium | A group A person on a group B-only system, or the reverse |\n"
        "| Dormant account | Low | No login for longer than the dormancy limit, or never |")
