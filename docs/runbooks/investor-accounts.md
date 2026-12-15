# Investor accounts: activation modes and admin approval

## Settings

| Variable | Values | Default | Meaning |
|---|---|---|---|
| `INVESTOR_REGISTRATION_ENABLED` | `true` / `false` | `false` | Registration and investor sign-in on the public form. Off on live until the owner says so. |
| `INVESTOR_ACCOUNT_ACTIVATION` | `email` / `admin_approval` / `email_and_approval` | `email` | How a new account becomes active. An unknown value falls back to `email`. |

Live plan: use `admin_approval` now (no mail needed). Switch to `email_and_approval` once SMTP is ready.
Both settings are read by the runtime from `platform.env` and need a restart to take effect.

## What each mode does

- **email**: the account is `PENDING_VERIFICATION`, the verification mail is sent, and the link activates it (`ACTIVE`).
- **admin_approval**: the account is `PENDING_APPROVAL`. No mail is sent. One HIGH alert (`INVESTOR_PENDING_APPROVAL`) is raised for the admin. The investor sees "تم استلام طلبك…".
- **email_and_approval**: the account is `PENDING_VERIFICATION` and the mail is sent. After the link it becomes `PENDING_APPROVAL` and the alert is raised. The approval tab then shows "البريد مؤكد".

Sign-in for a pending or rejected account is only explained after the correct password. A wrong password gets the usual generic failure.

## Deciding an account

Open المستثمرون → بانتظار الموافقة (admin only; the analyst cannot decide).

- **قبول** activates the account. The investor answers the questionnaire on first sign-in.
- **رفض** rejects it. The optional reason is shown to the investor when they sign in.
- **رفض المحدد** rejects the ticked accounts in one action (up to 100). Accounts that are no longer pending are skipped.

Every decision is an audit row (`INVESTOR_APPROVED` / `INVESTOR_REJECTED`) with the admin's user id, the time, and for a rejection the reason. The alert for the account is resolved at the same time.

Pending accounts cannot be switched on or off from the profile; they must go through a decision.

## Retention (dry-run first)

```powershell
python scripts/investor_retention.py            # dry-run: prints counts and investor ids only
python scripts/investor_retention.py --apply    # performs the purge and anonymisation
```

Pending accounts (`PENDING_APPROVAL`) not decided within 30 days are purged. The unverified-email purge (7 days) and the inactive-account rules are unchanged. A purge resolves the account's pending alert with the reason `purged`.

## Going live

1. `INVESTOR_ACCOUNT_ACTIVATION=admin_approval` must be SET on live. Email activation needs SMTP, which is not configured, so admin approval is the live mode (`email_and_approval` only once SMTP is ready).
2. `INVESTOR_REGISTRATION_ENABLED` stays off (`false`) until the owner says to turn registration on. Turning it on is the owner's decision, not part of deployment.
