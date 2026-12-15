"""Investor accounts, Phase 1 (2026-12-10): auth separation, login parity, consent, verification, questionnaire
versioning, matching rules, analyst aggregates, audited export, role conversion and the feature flag."""
from __future__ import annotations

import importlib.util
import json
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import security as staff_security
from app.models import (AuditEvent, Base, InvestorAccount, InvestorConsent, InvestorDeletionRequest,
                        InvestorExportAudit, InvestorProfileAnswer, InvestorSession, PrivacyNoticeVersion,
                        QuestionnaireOption, QuestionnaireQuestion, QuestionnaireVersion, Source, SystemSetting, User)
from app.investors import accounts, auth as iauth, matching, privacy, questionnaire, security as isec, tiers
from app.investors.settings import DEFAULT_TIERS, validate_thresholds
from tests.test_alert_sound_stream import _cookies, client_and_factory  # noqa: F401  (fixture)

# Generated per run: test values only, never a stored credential.
PASSWORD = "Aa1-" + secrets.token_urlsafe(16)
WRONG = "Bb2-" + secrets.token_urlsafe(16)
NOW = datetime.now(timezone.utc)
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    """The in-memory limiter is process-wide; each test starts with empty buckets."""
    staff_security._login_attempts.clear()
    yield
    staff_security._login_attempts.clear()


@pytest.fixture()
def flag_on(monkeypatch, tmp_path):
    monkeypatch.setenv("INVESTOR_REGISTRATION_ENABLED", "true")
    monkeypatch.setenv("INVESTOR_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.delenv("SMTP_HOST", raising=False)
    return tmp_path / "outbox"


def _form(client, *, email, password=PASSWORD, privacy_ok=True, website="", name="سارة الأحسائية",
          mobile="0555123456", notifications=False, age=10):
    token = isec.form_token(now=time.time() - age)
    return client.post("/api/investor/register", json={
        "name": name, "email": email, "mobile": mobile, "organization": "مكتب الأحساء",
        "password": password, "privacy_accepted": privacy_ok, "notifications_accepted": notifications,
        "website": website, "form_token": token})


def _outbox_token(folder) -> str:
    files = sorted(Path(folder).glob("verify-*.txt"))
    assert files, "no verification mail was written"
    text = files[-1].read_text(encoding="utf-8")
    return text.split("verify_investor=")[1].split()[0]


def _register_and_verify(client, factory, flag_on, email="investor@example.test"):
    assert _form(client, email=email).status_code == 202
    token = _outbox_token(flag_on)
    assert client.post("/api/investor/verify", json={"token": token}).status_code == 200
    with factory() as db:
        return db.scalar(select(InvestorAccount).where(InvestorAccount.email == email)).id


def _investor_login(client, email=None, password=PASSWORD):
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    cookie = response.cookies.get(iauth.COOKIE)
    return response, cookie


def _seed_questionnaire(factory):
    with factory.begin() as db:
        questionnaire.seed_v1(db)


# ---------- flag, consent, bot checks, password policy ----------
def test_registration_is_off_by_default_and_refuses_everything(client_and_factory, monkeypatch):
    monkeypatch.delenv("INVESTOR_REGISTRATION_ENABLED", raising=False)
    client, _ = client_and_factory
    assert client.get("/api/investor/status").json() == {"enabled": False}
    assert client.get("/api/investor/register-token").status_code == 404
    assert _form(client, email="off@example.test").status_code == 404


def test_consent_to_the_privacy_notice_is_required(client_and_factory, flag_on):
    client, factory = client_and_factory
    response = _form(client, email="noconsent@example.test", privacy_ok=False)
    assert response.status_code == 422
    with factory() as db:
        assert db.scalar(select(InvestorAccount).where(InvestorAccount.email == "noconsent@example.test")) is None


def test_the_honeypot_stores_nothing_and_answers_like_success(client_and_factory, flag_on):
    client, factory = client_and_factory
    response = _form(client, email="bot@example.test", website="http://spam.example")
    assert response.status_code == 202
    with factory() as db:
        assert db.scalar(select(InvestorAccount).where(InvestorAccount.email == "bot@example.test")) is None


def test_a_form_submitted_too_fast_is_refused(client_and_factory, flag_on):
    client, _ = client_and_factory
    assert _form(client, email="fast@example.test", age=0).status_code == 422


def test_a_forged_form_token_is_refused():
    assert isec.form_token_problem("not-a-token") is not None


def test_registration_is_rate_limited_per_address(client_and_factory, flag_on, monkeypatch):
    client, _ = client_and_factory
    monkeypatch.setattr("app.investor_routes.REGISTER_LIMIT_PER_HOUR", 2)
    assert _form(client, email="r1@example.test").status_code == 202
    assert _form(client, email="r2@example.test").status_code == 202
    assert _form(client, email="r3@example.test").status_code == 429


@pytest.mark.parametrize("password,email", [
    ("short1", "a@example.test"),                    # too short
    ("abcdefghijklmnop", "a@example.test"),          # no digit
    ("123456789012", "a@example.test"),              # no letter
    ("person-2026-pass", "person@example.test"),     # contains the email name
    ("password1234", "a@example.test"),              # on the common list
])
def test_the_password_policy_refuses_weak_passwords(password, email):
    assert isec.password_problem(password, email) is not None


def test_a_strong_password_passes_the_policy():
    assert isec.password_problem("Sahara-Oasis-2026!", "investor@example.test") is None


# ---------- verification flow (DEV outbox) ----------
def test_verification_mail_goes_to_the_outbox_and_activates_the_account(client_and_factory, flag_on):
    client, factory = client_and_factory
    account_id = _register_and_verify(client, factory, flag_on)
    with factory() as db:
        account = db.get(InvestorAccount, account_id)
        assert account.status == "ACTIVE" and account.email_verified_at is not None
        assert db.scalar(select(InvestorConsent.id).where(InvestorConsent.investor_id == account_id,
                                                          InvestorConsent.consent_type == "PRIVACY")) is not None


def test_a_verification_link_works_once(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on)
    token = _outbox_token(flag_on)
    assert client.post("/api/investor/verify", json={"token": token}).status_code == 400


def test_an_unverified_account_cannot_sign_in_even_with_the_right_password(client_and_factory, flag_on):
    client, _ = client_and_factory
    _form(client, email="pending@example.test")
    response, cookie = _investor_login(client, "pending@example.test")
    assert response.status_code == 403 and cookie is None
    assert "تأكيد البريد" in response.json()["detail"]


def test_the_outbox_is_refused_in_production(monkeypatch, tmp_path):
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("SECRET_KEY", "x" * 40)
    from app.investors import mailer
    with pytest.raises(RuntimeError):
        mailer.send_verification("a@example.test", "A", "t")


# ---------- login parity and auth separation ----------
def test_wrong_password_and_unknown_email_get_the_same_answer_for_investors(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="parity@example.test")
    wrong_password, _ = _investor_login(client, "parity@example.test", password=WRONG)
    unknown_email, _ = _investor_login(client, "nobody@example.test", password=WRONG)
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert wrong_password.json() == unknown_email.json()


def test_login_spends_one_hash_check_whether_or_not_the_email_exists(client_and_factory, flag_on, monkeypatch):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="timing@example.test")
    calls = []
    real = iauth.verify_password

    def counting(password, encoded):
        calls.append(encoded[:8])
        return real(password, encoded)

    monkeypatch.setattr(iauth, "verify_password", counting)
    monkeypatch.setattr(isec, "verify_password", counting)
    _investor_login(client, "timing@example.test", password=WRONG)
    unknown_before = len(calls)
    _investor_login(client, "nobody-here@example.test", password=WRONG)
    assert len(calls) - unknown_before == unknown_before, "unknown emails must cost the same hash work"


def test_the_staff_wrong_password_answer_matches_the_investor_one(client_and_factory, flag_on):
    client, factory = client_and_factory
    with factory.begin() as db:
        db.add(User(email="staffparity@example.test", display_name="S", role="analyst",
                    password_hash=staff_security.hash_password(PASSWORD), is_active=True, created_at=NOW))
    staff, _ = _investor_login(client, "staffparity@example.test", password=WRONG)
    unknown, _ = _investor_login(client, "unknown-person@example.test", password=WRONG)
    assert staff.status_code == unknown.status_code == 401
    assert staff.json() == unknown.json()


def test_an_investor_cookie_cannot_reach_staff_or_admin_endpoints(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="sepa@example.test")
    _, cookie = _investor_login(client, "sepa@example.test")
    assert cookie
    investor = {iauth.COOKIE: cookie}
    assert client.get("/api/admin/users", cookies=investor).status_code == 401
    assert client.get("/api/admin/investors", cookies=investor).status_code == 401
    assert client.get("/api/admin/investors/demand", cookies=investor).status_code == 401
    assert client.get("/api/auth/me", cookies=investor).status_code == 401
    assert client.get("/api/investor/me", cookies=investor).status_code == 200


def test_a_staff_session_cannot_act_as_an_investor(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="stafftry@example.test")
    staff = _cookies(factory, "admin")
    assert client.get("/api/investor/me", cookies=staff).status_code == 401
    assert client.get("/api/investor/matches", cookies=staff).status_code == 401
    assert client.put("/api/investor/answers", json={"answers": {}}, cookies=staff).status_code == 401


def test_investor_sessions_end_on_logout(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="logout@example.test")
    _, cookie = _investor_login(client, "logout@example.test")
    assert client.post("/api/investor/logout", cookies={iauth.COOKIE: cookie}).status_code == 200
    assert client.get("/api/investor/me", cookies={iauth.COOKIE: cookie}).status_code == 401


# ---------- one email, one account type; role conversion refused ----------
def test_an_investor_email_cannot_become_a_staff_user(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="dual@example.test")
    admin = _cookies(factory, "admin")
    response = client.post("/api/admin/users", json={"email": "dual@example.test", "display_name": "x",
                                                     "role": "analyst", "password": PASSWORD}, cookies=admin)
    assert response.status_code == 409


def test_a_staff_email_cannot_register_as_an_investor(client_and_factory, flag_on):
    client, factory = client_and_factory
    with factory.begin() as db:
        db.add(User(email="staffmail@example.test", display_name="S", role="viewer",
                    password_hash=staff_security.hash_password(PASSWORD), is_active=True, created_at=NOW))
    assert _form(client, email="staffmail@example.test").status_code == 202  # same answer, nothing stored
    with factory() as db:
        assert db.scalar(select(InvestorAccount).where(InvestorAccount.email == "staffmail@example.test")) is None


def test_admin_can_create_an_investor_from_the_users_form(client_and_factory, flag_on):
    client, factory = client_and_factory
    admin = _cookies(factory, "admin")
    response = client.post("/api/admin/users", json={"email": "made-by-admin@example.test", "display_name": "أحمد",
                                                     "role": "investor", "password": PASSWORD, "mobile": "0555000111",
                                                     "consent_confirmed": True}, cookies=admin)
    assert response.status_code == 200
    assert response.json()["kind"] == "investor"
    with factory() as db:
        assert db.scalar(select(User).where(User.email == "made-by-admin@example.test")) is None
        assert db.scalar(select(InvestorAccount).where(InvestorAccount.email == "made-by-admin@example.test")).status == "ACTIVE"


def test_converting_a_staff_user_to_investor_is_refused_with_the_owner_message(client_and_factory):
    client, factory = client_and_factory
    with factory.begin() as db:
        staff = User(email="convert@example.test", display_name="C", role="analyst",
                     password_hash=staff_security.hash_password(PASSWORD), is_active=True, created_at=NOW)
        db.add(staff)
        db.flush()
        staff_id = staff.id
    admin = _cookies(factory, "admin")
    response = client.post(f"/api/admin/users/{staff_id}/role", json={"role": "investor"}, cookies=admin)
    assert response.status_code == 409
    assert response.json()["detail"] == accounts.ROLE_CONVERSION_MESSAGE


def test_converting_an_investor_to_staff_is_refused(client_and_factory, flag_on):
    client, factory = client_and_factory
    investor_id = _register_and_verify(client, factory, flag_on, email="tostaff@example.test")
    admin = _cookies(factory, "admin")
    response = client.post(f"/api/admin/investors/{investor_id}/role", json={"role": "analyst"}, cookies=admin)
    assert response.status_code == 409
    assert response.json()["detail"] == accounts.ROLE_CONVERSION_MESSAGE


def test_staff_role_changes_between_staff_roles_still_work(client_and_factory):
    client, factory = client_and_factory
    with factory.begin() as db:
        staff = User(email="staffrole@example.test", display_name="R", role="viewer",
                     password_hash=staff_security.hash_password(PASSWORD), is_active=True, created_at=NOW)
        db.add(staff)
        db.flush()
        staff_id = staff.id
    response = client.post(f"/api/admin/users/{staff_id}/role", json={"role": "analyst"}, cookies=_cookies(factory, "admin"))
    assert response.status_code == 200 and response.json()["role"] == "analyst"


def test_admin_can_disable_and_enable_an_investor(client_and_factory, flag_on):
    client, factory = client_and_factory
    investor_id = _register_and_verify(client, factory, flag_on, email="toggle@example.test")
    admin = _cookies(factory, "admin")
    assert client.post(f"/api/admin/investors/{investor_id}/status", json={"active": False}, cookies=admin).status_code == 200
    response, cookie = _investor_login(client, "toggle@example.test")
    assert response.status_code == 401 and cookie is None
    assert client.post(f"/api/admin/investors/{investor_id}/status", json={"active": True}, cookies=admin).status_code == 200
    _, cookie = _investor_login(client, "toggle@example.test")
    assert cookie


# ---------- questionnaire ----------
def test_the_seed_creates_version_one_once(client_and_factory):
    _, factory = client_and_factory
    with factory.begin() as db:
        assert questionnaire.seed_v1(db) is not None
    with factory.begin() as db:
        assert questionnaire.seed_v1(db) is None
        assert db.query(QuestionnaireVersion).count() == 1


def test_matching_questions_are_locked_and_present(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    with factory() as db:
        version = questionnaire.current_version(db)
        questionnaire.check_matching_intact(db, version)
        locked = {q.question_key for q in db.query(QuestionnaireQuestion).filter_by(version_id=version.id) if q.is_locked}
        assert locked == questionnaire.MATCHING_KEYS


def test_an_edit_creates_a_new_version_and_old_answers_keep_their_labels(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    investor_id = _register_and_verify(client, factory, flag_on, email="versions@example.test")
    _, cookie = _investor_login(client, "versions@example.test")
    answers = {"investor_type": "individual", "budget": "500k_5m", "sectors": ["sector_0"],
               "opportunity_kind": "both", "location": "any", "timeline": "now"}
    assert client.put("/api/investor/answers", json={"answers": answers}, cookies={iauth.COOKIE: cookie}).status_code == 200
    admin = _cookies(factory, "admin")
    response = client.post("/api/admin/questionnaire/options", json={
        "question_key": "budget", "changes": [{"option_key": "500k_5m", "label": "500 ألف – 5 مليون (معدّل)"}],
        "note": "اختبار"}, cookies=admin)
    assert response.status_code == 200 and response.json()["version_no"] == 2
    with factory() as db:
        old_answer = db.scalar(select(InvestorProfileAnswer).where(InvestorProfileAnswer.investor_id == investor_id,
                                                                   InvestorProfileAnswer.question_key == "budget"))
        assert old_answer.label_snapshot == "500 ألف – 5 مليون ريال"
        assert old_answer.version_id == db.scalar(select(QuestionnaireVersion.id).where(QuestionnaireVersion.version_no == 1))


def test_matching_options_can_be_relabelled_but_never_removed(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    response = client.post("/api/admin/questionnaire/options", json={
        "question_key": "budget", "changes": [{"option_key": "missing_option", "label": "x"}], "note": ""}, cookies=admin)
    assert response.status_code == 422


def test_an_info_question_is_stored_and_never_used_for_matching(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    response = client.post("/api/admin/questionnaire/info-questions", json={
        "key": "source_of_interest", "label": "كيف عرفت المنصة؟", "multi": False}, cookies=admin)
    assert response.status_code == 200
    with factory() as db:
        version = questionnaire.current_version(db)
        info = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.version_id == version.id,
                                                            QuestionnaireQuestion.question_key == "source_of_interest"))
        assert info.kind == "INFO" and info.matching_dimension is None and info.is_locked is False


def test_an_info_question_cannot_take_a_matching_key(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    response = client.post("/api/admin/questionnaire/info-questions", json={
        "key": "budget", "label": "x", "multi": False}, cookies=_cookies(factory, "admin"))
    assert response.status_code == 409


def test_answers_are_validated_against_the_version(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    with factory() as db:
        version = questionnaire.current_version(db)
        with pytest.raises(Exception) as excinfo:
            questionnaire.validate_answers(db, version, {"budget": "not-an-option"})
        assert "422" in str(getattr(excinfo.value, "status_code", "")) or "غير صالح" in str(excinfo.value.detail)
        with pytest.raises(Exception):
            questionnaire.validate_answers(db, version, {"budget": ["under_500k", "5m_50m"]})


# ---------- matching ----------
def _opp(opportunity_type, area, sector="تجاري", city="الأحساء", deadline=None):
    return SimpleNamespace(opportunity_type=opportunity_type, land_area_sqm=area, sector=sector, city=city,
                           submission_deadline=deadline, id=1, title_ar="فرصة")


def _profile(budget="500k_5m", kind="both", sectors=("تجاري",), location="*", timeline="LATER"):
    return {"budget": budget, "kind": kind, "sectors": set(sectors), "location": location, "timeline": timeline}


TODAY = datetime(2026, 12, 10).date()


@pytest.mark.parametrize("budget,opportunity,expected", [
    ("under_500k", ("تأجير مؤقت", 2000), True),    # all rentals
    ("under_500k", ("تأجير مؤقت", 400), True),
    ("under_500k", ("استثمار", 500), True),        # small investments
    ("under_500k", ("استثمار", 5000), False),
    ("500k_5m", ("تأجير مؤقت", 2000), True),       # large rentals
    ("500k_5m", ("تأجير مؤقت", 400), False),
    ("500k_5m", ("استثمار", 500), True),
    ("500k_5m", ("استثمار", 5000), True),          # medium investment
    ("500k_5m", ("استثمار", 25000), False),        # large investment is outside this band
    ("5m_50m", ("تأجير مؤقت", 2000), False),       # rentals are not in this band
    ("5m_50m", ("استثمار", 5000), True),
    ("5m_50m", ("استثمار", 25000), True),
    ("5m_50m", ("استثمار", 500), False),
    ("over_50m", ("استثمار", 25000), True),        # only large investments
    ("over_50m", ("استثمار", 5000), False),
    ("over_50m", ("تأجير مؤقت", 2000), False),
])
def test_each_budget_band_matches_the_owner_table(budget, opportunity, expected):
    opp = _opp(opportunity[0], opportunity[1])
    result = matching.score_opportunity(opp, _profile(budget=budget), TODAY)
    assert (result is not None) is expected


def test_untyped_opportunities_are_kept_and_get_no_budget_points():
    typed = matching.score_opportunity(_opp("استثمار", 5000), _profile(budget="5m_50m"), TODAY)
    untyped = matching.score_opportunity(_opp(None, None), _profile(budget="5m_50m"), TODAY)
    assert untyped is not None
    assert typed[0] > untyped[0]
    assert any("نوع الفرصة غير محدد" in gap for gap in untyped[3])


def test_the_kind_choice_filters_typed_opportunities():
    assert matching.score_opportunity(_opp("استثمار", 500), _profile(kind="short_rent"), TODAY) is None
    assert matching.score_opportunity(_opp("تأجير مؤقت", 400), _profile(kind="long_investment"), TODAY) is None


def test_open_deadlines_come_first_and_missing_deadlines_are_flagged():
    open_ = matching.score_opportunity(_opp("استثمار", 500, deadline="2027-01-15"), _profile(budget="under_500k"), TODAY)
    none = matching.score_opportunity(_opp("استثمار", 500, deadline=None), _profile(budget="under_500k"), TODAY)
    past = matching.score_opportunity(_opp("استثمار", 500, deadline="2026-01-01"), _profile(budget="under_500k"), TODAY)
    assert open_[1] == 0 and none[1] == 1 and past[1] == 2
    assert any("موعد التقديم غير مذكور" in gap for gap in none[3])


def test_the_explanation_is_plain_arabic_and_carries_no_amount():
    score, group, reasons, gaps = matching.score_opportunity(
        _opp("استثمار", 5000, sector="تجاري", city="الأحساء", deadline="2027-01-15"),
        _profile(budget="5m_50m", kind="long_investment", sectors=("تجاري",), location="الأحساء", timeline="NOW"), TODAY)
    text = " . ".join(reasons)
    assert "تناسب نوع ما تبحث عنه" in text and "القطاع «تجاري» ضمن اهتماماتك" in text
    assert "حجمها متوسطة" in text and "الميزانية التي اخترتها" in text
    assert "آخر موعد للتقديم 2027-01-15" in text
    assert "ريال" not in text and "SAR" not in text
    assert matching.DISCLAIMER == "التطابق استرشادي ولا يمثل قيمة استثمارية رسمية."


def test_the_score_never_exceeds_one_hundred():
    score, *_ = matching.score_opportunity(_opp("استثمار", 500, deadline="2027-01-15"),
                                           _profile(budget="under_500k", kind="both", sectors=("تجاري",), location="الأحساء",
                                                    timeline="NOW"), TODAY)
    assert 0 < score <= 100


def test_tier_edges_follow_the_audited_thresholds():
    assert tiers.tier_of("استثمار", 999) == "صغيرة" and tiers.tier_of("استثمار", 1000) == "متوسطة"
    assert tiers.tier_of("استثمار", 19999) == "متوسطة" and tiers.tier_of("استثمار", 20000) == "كبيرة"
    assert tiers.tier_of("تأجير مؤقت", 400) == "صغيرة" and tiers.tier_of("تأجير مؤقت", 401) == "متوسطة"
    assert tiers.tier_of("تأجير مؤقت", 1500) == "متوسطة" and tiers.tier_of("تأجير مؤقت", 1501) == "كبيرة"
    assert tiers.tier_of(None, 500) is None and tiers.tier_of("استثمار", None) is None


def test_admin_tier_thresholds_are_validated():
    assert validate_thresholds(DEFAULT_TIERS) == DEFAULT_TIERS
    with pytest.raises(ValueError):
        validate_thresholds({"investment": {"small_below": 30000, "large_from": 20000}})
    with pytest.raises(ValueError):
        validate_thresholds({"rental": {"small_max": -1}})


def test_the_questionnaire_option_targets_map_answers_to_data_values(client_and_factory):
    _, factory = client_and_factory
    _seed_questionnaire(factory)
    with factory() as db:
        version = questionnaire.current_version(db)
        targets = questionnaire.option_targets(db, version.id)
        assert targets["opportunity_kind"]["short_rent"] == "تأجير مؤقت"
        assert targets["opportunity_kind"]["long_investment"] == "استثمار"
        assert targets["location"]["any"] == "*"
        assert targets["sectors"]["other"] == "أخرى"


# ---------- privacy notice ----------
def test_the_privacy_notice_is_a_marked_placeholder_until_approved(client_and_factory):
    client, factory = client_and_factory
    with factory.begin() as db:
        privacy.ensure_placeholder_notice(db)
    response = client.get("/api/investor/privacy-notice")
    assert response.json()["is_placeholder"] is True
    assert "مسودة — بانتظار اعتماد الهيئة" in response.json()["body"]


def test_an_admin_can_publish_a_new_notice_version(client_and_factory):
    client, factory = client_and_factory
    admin = _cookies(factory, "admin")
    body = "نص إشعار خصوصية معتمد من الهيئة يبين البيانات المجمعة والغرض منها وحقوق المستثمر في الاطلاع والحذف."
    response = client.post("/api/admin/privacy-notice", json={"body": body, "is_placeholder": False}, cookies=admin)
    assert response.status_code == 200 and response.json()["is_placeholder"] is False


# ---------- analyst aggregates, audited export and personal-data access ----------
def test_analysts_see_aggregates_only(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="agg@example.test")
    analyst = _cookies(factory, "analyst")
    assert client.get("/api/admin/investors", cookies=analyst).status_code == 403
    assert client.get("/api/admin/investors/export.xlsx", cookies=analyst).status_code == 403
    demand = client.get("/api/admin/investors/demand", cookies=analyst)
    assert demand.status_code == 200
    text = json.dumps(demand.json(), ensure_ascii=False)
    assert "agg@example.test" not in text and "@" not in text


def test_the_demand_dashboard_masks_small_cells(client_and_factory):
    client, factory = client_and_factory
    demand = client.get("/api/admin/investors/demand", cookies=_cookies(factory, "admin")).json()
    assert demand["min_cell"] == 5
    assert all(isinstance(row["investors"], (int, str)) for row in demand["by_sector"])


def test_the_admin_export_is_audited_with_who_when_and_how_many(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="exp@example.test")
    admin = _cookies(factory, "admin")
    response = client.get("/api/admin/investors/export.xlsx", cookies=admin)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")
    with factory() as db:
        export_row = db.scalar(select(InvestorExportAudit).order_by(InvestorExportAudit.id.desc()))
        assert export_row.scope == "LIST" and export_row.row_count >= 1 and export_row.user_id is not None
        event = db.scalar(select(AuditEvent).where(AuditEvent.event_type == "INVESTOR_EXPORT").order_by(AuditEvent.id.desc()))
        assert event is not None and event.request_metadata["rows"] >= 1


def test_viewing_a_profile_is_audited(client_and_factory, flag_on):
    client, factory = client_and_factory
    investor_id = _register_and_verify(client, factory, flag_on, email="view@example.test")
    response = client.get(f"/api/admin/investors/{investor_id}", cookies=_cookies(factory, "admin"))
    assert response.status_code == 200 and response.json()["email"] == "view@example.test"
    with factory() as db:
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.event_type == "INVESTOR_PROFILE_VIEWED")) is not None


def test_the_investor_database_lists_and_filters(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="list@example.test")
    admin = _cookies(factory, "admin")
    everyone = client.get("/api/admin/investors?limit=50", cookies=admin).json()
    assert everyone["total"] >= 1
    only_pending = client.get("/api/admin/investors?status=PENDING_VERIFICATION", cookies=admin).json()
    assert all(item["status"] == "PENDING_VERIFICATION" for item in only_pending["items"])
    found = client.get("/api/admin/investors?q=list@example", cookies=admin).json()
    assert found["total"] == 1


# ---------- retention (dry-run and apply, investor tables only) ----------
def test_retention_dry_run_changes_nothing_and_apply_purges_and_anonymises(client_and_factory, flag_on):
    import importlib
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    retention = importlib.import_module("investor_retention")
    client, factory = client_and_factory
    old = NOW - timedelta(days=30)
    with factory.begin() as db:
        db.add(InvestorAccount(email="old-pending@example.test", display_name="P", mobile="0555000000",
                               password_hash="x", status="PENDING_VERIFICATION", created_at=old))
        db.add(InvestorAccount(email="long-idle@example.test", display_name="I", mobile="0555000001", password_hash="x",
                               status="ACTIVE", email_verified_at=old, created_at=old - timedelta(days=900),
                               last_login_at=old - timedelta(days=900)))
    dry = retention.run(apply=False, session_factory=factory, now=NOW)
    assert dry["purge_accounts"] == 1 and dry["anonymise_accounts"] == 1 and dry["applied"] == 0
    with factory() as db:
        assert db.scalar(select(InvestorAccount).where(InvestorAccount.email == "old-pending@example.test")) is not None
    applied = retention.run(apply=True, session_factory=factory, now=NOW)
    assert applied["applied"] == 2
    with factory() as db:
        assert db.scalar(select(InvestorAccount).where(InvestorAccount.email == "old-pending@example.test")) is None
        anonymised = db.scalar(select(InvestorAccount).where(InvestorAccount.status == "DELETED"))
        assert anonymised.display_name == "حساب محذوف" and anonymised.email.endswith("@deleted.invalid")
        assert db.scalar(select(User.id)) is None  # staff rows untouched by the investor command


def test_a_deletion_request_is_immediate_and_completed_after_the_grace_period(client_and_factory, flag_on):
    import importlib
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    retention = importlib.import_module("investor_retention")
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="delete-me@example.test")
    _, cookie = _investor_login(client, "delete-me@example.test")
    response = client.post("/api/investor/deletion-request", json={"confirm": True}, cookies={iauth.COOKIE: cookie})
    assert response.status_code == 200 and response.json()["status"] == "DELETION_REQUESTED"
    assert client.get("/api/investor/me", cookies={iauth.COOKIE: cookie}).status_code == 401
    later = NOW + timedelta(days=31)
    report = retention.run(apply=True, session_factory=factory, now=later)
    assert report["anonymise_accounts"] == 1
    with factory() as db:
        assert db.scalar(select(InvestorDeletionRequest.completed_at).where(InvestorDeletionRequest.completed_at.isnot(None))) is not None


def test_profile_updates_are_validated(client_and_factory, flag_on):
    client, factory = client_and_factory
    _register_and_verify(client, factory, flag_on, email="profile@example.test")
    _, cookie = _investor_login(client, "profile@example.test")
    bad = client.patch("/api/investor/me", json={"mobile": "12345"}, cookies={iauth.COOKIE: cookie})
    assert bad.status_code == 422
    good = client.patch("/api/investor/me", json={"mobile": "+966 555 123 456"}, cookies={iauth.COOKIE: cookie})
    assert good.status_code == 200 and good.json()["mobile"] == "0555123456"


# ---------- migrations 0034 and 0035 match the models ----------
def test_migrations_0034_to_0037_create_exactly_the_investor_model_tables(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    engine = create_engine(f"sqlite:///{tmp_path / 'mig.db'}")
    Base.metadata.tables["users"].create(engine)
    Base.metadata.tables["opportunities"].create(engine)
    names = ("0034_investor_accounts", "0035_investor_questionnaire", "0037_investor_workspace")
    with engine.begin() as connection:
        context = MigrationContext.configure(connection)
        for name in names:
            spec = importlib.util.spec_from_file_location(name, ROOT / "migrations" / "versions" / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            with Operations.context(context):
                module.upgrade()
    created = set(inspect(engine).get_table_names())
    investor_tables = {t for t in Base.metadata.tables if t.startswith(("investor_", "questionnaire_", "privacy_notice"))}
    assert investor_tables <= created, investor_tables - created
    for name in investor_tables:
        migrated = {c["name"] for c in inspect(engine).get_columns(name)}
        modelled = {c.name for c in Base.metadata.tables[name].columns}
        assert migrated == modelled, (name, migrated ^ modelled)


def test_the_investor_tables_are_not_in_users(client_and_factory):
    _, factory = client_and_factory
    with factory() as db:
        assert "investor" not in {u.role for u in db.scalars(select(User)).all()}
        assert InvestorAccount.__tablename__ != User.__tablename__


def test_every_revision_id_fits_the_alembic_version_column():
    """alembic_version.version_num is VARCHAR(32) on PostgreSQL; a longer id passes SQLite tests but fails on DEV.

    Scoped to migrations from 0034 on: 0008_wave2_content_location_taxonomy (36 characters) predates this rule and is
    already applied on DEV, so history is not rewritten here.
    """
    import re
    for path in sorted((ROOT / "migrations" / "versions").glob("*.py")):
        if int(path.name[:4]) < 34:
            continue
        match = re.search(r'^revision\s*=\s*"([^"]+)"', path.read_text(encoding="utf-8"), re.M)
        assert match, path.name
        assert len(match.group(1)) <= 32, (path.name, len(match.group(1)))


def test_the_runtime_passes_the_investor_flag_through_to_the_app():
    """platform.env values reach the app only through PASS_THROUGH (found on DEV: the flag was dropped)."""
    from sharakat_runtime.config import PASS_THROUGH
    assert "INVESTOR_REGISTRATION_ENABLED" in PASS_THROUGH and "INVESTOR_OUTBOX_DIR" in PASS_THROUGH


def test_the_user_list_marks_investor_rows_so_their_ids_cannot_be_mistaken_for_staff(client_and_factory, flag_on):
    client, factory = client_and_factory
    investor_id = _register_and_verify(client, factory, flag_on, email="listkind@example.test")
    rows = client.get("/api/admin/users", cookies=_cookies(factory, "admin")).json()
    investor_rows = [row for row in rows if row.get("kind") == "investor"]
    assert any(row["id"] == investor_id and row["role"] == "investor" for row in investor_rows)
    assert all(row.get("kind") == "staff" for row in rows if row not in investor_rows)


# ---------- questionnaire editor: draft save through the real HTTP stack ----------
def _draft_from_current(client, admin):
    current = client.get("/api/admin/questionnaire", cookies=admin).json()["current"]
    return {"note": "", "questions": [
        {"key": q["key"], "label": q["label"], "kind": q["kind"], "multi": q["multi"], "active": q["active"],
         "required": q["required"],
         "options": [{"key": o["key"], "label": o["label"], "maps_to": o.get("maps_to"), "active": o.get("active", True)}
                     for o in q["options"]]}
        for q in current["questions"]]}


def _find(draft, key):
    return next(q for q in draft["questions"] if q["key"] == key)


def test_editor_is_admin_only_over_http(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    analyst = _cookies(factory, "analyst")
    assert client.get("/api/admin/questionnaire", cookies=analyst).status_code == 403
    valid = _draft_from_current(client, _cookies(factory, "admin"))
    assert client.put("/api/admin/questionnaire/draft", json=valid, cookies=analyst).status_code == 403
    _register_and_verify(client, factory, flag_on, email="editor-investor@example.test")
    _, cookie = _investor_login(client, "editor-investor@example.test")
    assert client.get("/api/admin/questionnaire", cookies={iauth.COOKIE: cookie}).status_code == 401


def test_editor_saves_a_new_version_end_to_end_as_admin(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    # add an official sector option, add an information question (required), and hide a second one
    sectors = _find(draft, "sectors")
    sectors["options"].append({"key": "sector_new_ok", "label": "الزراعة الذكية", "maps_to": "الزراعة", "active": True})
    draft["questions"].append({"key": "source_of_interest", "label": "كيف عرفت المنصة؟", "kind": "INFO", "multi": False,
                               "active": True, "required": True,
                               "options": [{"key": "ads", "label": "إعلان", "active": True},
                                           {"key": "friend", "label": "توصية", "active": True}]})
    draft["questions"].append({"key": "old_question", "label": "سؤال سابق", "kind": "INFO", "multi": False,
                               "active": False, "required": False, "options": []})
    response = client.put("/api/admin/questionnaire/draft", json={**draft, "note": "اختبار الحفظ"}, cookies=admin)
    assert response.status_code == 200, response.text
    assert response.json()["version_no"] == 2
    current = client.get("/api/admin/questionnaire", cookies=admin).json()
    assert current["versions"][0]["version_no"] == 2 and current["versions"][0]["note"] == "اختبار الحفظ"
    assert current["versions"][0]["saved_by"] and current["versions"][0]["published_at"]
    keys = {q["key"]: q for q in current["current"]["questions"]}
    assert keys["old_question"]["active"] is False  # hidden, kept
    assert keys["source_of_interest"]["required"] is True
    # the investor sees the active questions only, and the required mark
    _register_and_verify(client, factory, flag_on, email="e2e-investor@example.test")
    _, cookie = _investor_login(client, "e2e-investor@example.test")
    investor_view = client.get("/api/investor/questionnaire", cookies={iauth.COOKIE: cookie}).json()["definition"]
    shown = {q["key"]: q for q in investor_view["questions"]}
    assert "old_question" not in shown and shown["source_of_interest"]["required"] is True
    assert "sector_new_ok" in [o["key"] for o in shown["sectors"]["options"]]


def test_a_matching_option_cannot_be_deleted_and_the_reason_is_given(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    _find(draft, "budget")["options"] = [o for o in _find(draft, "budget")["options"] if o["key"] != "5m_50m"]
    response = client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin)
    assert response.status_code == 422 and "لا يمكن حذف الخيار" in response.json()["detail"]


def test_a_matching_question_cannot_be_hidden(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    _find(draft, "timeline")["active"] = False
    response = client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin)
    assert response.status_code == 422 and "لا يمكن إخفاء" in response.json()["detail"]


def test_a_new_sector_must_map_to_an_official_value(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    _find(draft, "sectors")["options"].append({"key": "sector_bad", "label": "قطاع جديد", "maps_to": "قطاع غير رسمي", "active": True})
    response = client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin)
    assert response.status_code == 422 and "لا يطابق قواعد المطابقة" in response.json()["detail"]


def test_a_new_budget_option_must_be_an_existing_band(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    _find(draft, "budget")["options"].append({"key": "mid_new", "label": "ميزانية جديدة", "maps_to": "1m", "active": True})
    assert client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin).status_code == 422
    _find(draft, "budget")["options"][-1]["maps_to"] = "500k_5m"
    assert client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin).status_code == 200


def test_matching_questions_cannot_be_added_or_removed(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    draft["questions"].append({"key": "new_matching", "label": "سؤال مطابقة جديد", "kind": "MATCHING", "multi": False,
                               "active": True, "required": True, "options": [{"key": "a", "label": "أ", "maps_to": "x", "active": True}]})
    assert client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin).status_code == 422
    draft = _draft_from_current(client, admin)
    draft["questions"] = [q for q in draft["questions"] if q["key"] != "location"]
    response = client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin)
    assert response.status_code == 422


def test_information_questions_are_hidden_not_removed(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    draft["questions"].append({"key": "temp_q", "label": "سؤال مؤقت", "kind": "INFO", "multi": True, "active": True,
                               "required": False, "options": [{"key": "y", "label": "نعم", "active": True}]})
    assert client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin).status_code == 200
    draft = _draft_from_current(client, admin)
    draft["questions"] = [q for q in draft["questions"] if q["key"] != "temp_q"]
    response = client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin)
    assert response.status_code == 422 and "إخفاؤه" in response.json()["detail"]


def test_required_information_questions_block_the_answer_save(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    draft["questions"].append({"key": "must_q", "label": "سؤال إلزامي", "kind": "INFO", "multi": False, "active": True,
                               "required": True, "options": [{"key": "p", "label": "نعم", "active": True}]})
    assert client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin).status_code == 200
    _register_and_verify(client, factory, flag_on, email="required-q@example.test")
    _, cookie = _investor_login(client, "required-q@example.test")
    answers = {"investor_type": "individual", "budget": "500k_5m", "sectors": ["sector_0"],
               "opportunity_kind": "both", "location": "any", "timeline": "now"}
    refused = client.put("/api/investor/answers", json={"answers": answers}, cookies={iauth.COOKIE: cookie})
    assert refused.status_code == 422 and "سؤال إلزامي" in refused.json()["detail"]
    answers["must_q"] = "p"
    assert client.put("/api/investor/answers", json={"answers": answers}, cookies={iauth.COOKIE: cookie}).status_code == 200


def test_hidden_questions_survive_later_edits(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    draft["questions"].append({"key": "kept_hidden", "label": "مخفي", "kind": "INFO", "multi": False, "active": False,
                               "required": False, "options": []})
    assert client.put("/api/admin/questionnaire/draft", json=draft, cookies=admin).status_code == 200
    client.post("/api/admin/questionnaire/options", json={"question_key": "budget",
                "changes": [{"option_key": "under_500k", "label": "أقل من 500 ألف"}], "note": ""}, cookies=admin)
    current = client.get("/api/admin/questionnaire", cookies=admin).json()["current"]
    assert {q["key"]: q["active"] for q in current["questions"]}["kept_hidden"] is False


def test_the_draft_editor_keeps_the_seed_matching_rules_intact(client_and_factory):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    current = client.get("/api/admin/questionnaire", cookies=_cookies(factory, "admin")).json()
    assert current["matching_keys"] == sorted(questionnaire.MATCHING_KEYS)
    assert set(current["allowed_maps"]) == {"budget", "sectors", "opportunity_kind", "location", "timeline"}


def test_the_required_flag_lives_on_the_question_row_and_survives_a_copy(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    draft["questions"].append({"key": "source_of_interest", "label": "كيف عرفت المنصة؟", "kind": "INFO", "multi": False,
                               "active": True, "required": True, "options": []})
    saved = client.put("/api/admin/questionnaire/draft", json={"note": "إلزامي", "questions": draft["questions"]},
                       cookies=_cookies(factory, "admin"))
    assert saved.status_code == 200, saved.text
    with factory() as db:
        row = db.scalar(select(QuestionnaireQuestion).where(QuestionnaireQuestion.question_key == "source_of_interest",
                                                             QuestionnaireQuestion.version_id == questionnaire.current_version(db).id))
        assert row.is_required is True
    # the next copy keeps the flag without any separate setting
    draft2 = _draft_from_current(client, admin)
    draft2["note"] = "نسخة لاحقة"
    assert client.put("/api/admin/questionnaire/draft", json=draft2, cookies=admin).status_code == 200
    current = client.get("/api/admin/questionnaire", cookies=_cookies(factory, "admin")).json()["current"]
    assert next(q for q in current["questions"] if q["key"] == "source_of_interest")["required"] is True
    with factory() as db:
        assert db.scalar(select(SystemSetting).where(SystemSetting.key == "investor_questionnaire_required")) is None


def test_a_required_info_question_blocks_a_save_without_an_answer(client_and_factory, flag_on):
    client, factory = client_and_factory
    _seed_questionnaire(factory)
    admin = _cookies(factory, "admin")
    draft = _draft_from_current(client, admin)
    draft["questions"].append({"key": "referral", "label": "من أحالك؟", "kind": "INFO", "multi": False,
                               "active": True, "required": True, "options": []})
    assert client.put("/api/admin/questionnaire/draft", json={"note": "x", "questions": draft["questions"]},
                      cookies=_cookies(factory, "admin")).status_code == 200
    _register_and_verify(client, factory, flag_on, email="required-info@example.test")
    _, cookie = _investor_login(client, "required-info@example.test")
    body = {"budget": "500k_5m", "opportunity_kind": "both", "investor_type": "individual", "sectors": ["sector_0"],
            "location": "any", "timeline": "later"}
    refused = client.put("/api/investor/answers", json={"answers": body}, cookies={iauth.COOKIE: cookie})
    assert refused.status_code == 422 and "من أحالك" in refused.text
    accepted = client.put("/api/investor/answers", json={"answers": {**body, "referral": "صديق"}},
                          cookies={iauth.COOKIE: cookie})
    assert accepted.status_code == 200


@pytest.mark.parametrize("value, expected", [("false", False), ("0", False), ("no", False), ("", False), ("true", True), ("on", True)])
def test_status_reports_exactly_what_the_registration_gate_enforces(client_and_factory, monkeypatch, value, expected):
    """The status field and the POST gate read the same flag, so the page can never show a button the server refuses."""
    monkeypatch.setenv("INVESTOR_REGISTRATION_ENABLED", value)
    client, _ = client_and_factory
    assert client.get("/api/investor/status").json() == {"enabled": expected}
    refused = _form(client, email=f"gate-{value or 'empty'}@example.test").status_code == 404
    assert refused is (not expected)
