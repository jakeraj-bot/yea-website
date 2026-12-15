# Multi-factor authentication (design)

**Not implemented. Do not change live authentication in this PR.**

Jakera wants strong security **without** prompting at every login on a trusted private device.

## Requirements (D26)

- Enroll **at least two** verification methods before MFA is considered complete.
- Methods:
  1. **Passkeys / WebAuthn** (platform or roaming authenticator).
  2. **Authenticator-app TOTP** (RFC 6238).
  3. **Protected recovery codes** (generated once, hashed at rest, printable/downloadable at enrollment).
- User sets a **preferred** method and may use any other **enrolled** method.
- Do **not** randomly downgrade privileged authentication to a weaker method (no surprise email OTP; no SMS as the only factor).

## SMS (evaluate only — do not buy)

| Topic | Assessment |
|-------|------------|
| Cost | Typical US SMS OTP is usage-based (provider + per-message). Needs a paid gateway (Twilio or similar). **Do not purchase or activate.** |
| Security | SIM swap, SS7, and phishing make SMS weaker than WebAuthn/TOTP. NIST discourages SMS as a sole factor. |
| Abuse | Must rate-limit, CAPTCHA/lockout, and block premium-rate / international drain. |
| Fit | Optional **future** third factor after owner approval and budget — never a replacement for passkey/TOTP. |

## Trusted private devices

- After MFA success, offer “trust this device” on **private** computers only.
- Design default expiration: **30 days** (Jakera may pick another horizon later).
- Store a **hashed** device token server-side (user, user-agent hint, created, last seen, expires). Cookie is HttpOnly, Secure, SameSite.
- **Fresh MFA** required for: new device, sensitive financial execute, permission changes, security-settings changes, suspicious session (new country/ASN if later available — not required at launch), recovery-code use.
- User and Super Administrator can **revoke** a device or all sessions.
- Invalidate trust on: password reset, any factor add/remove, account suspension, security incident flag.
- **Shared school computers:** a site/kiosk flag (or “this is a shared computer” checkbox that cannot be skipped on designated machines) **blocks** persistent trust. Session ends at logout / browser close policy.

## Libraries (no custom cryptography)

Django 5.1 is already in `requirements.txt`. Prefer maintained packages:

| Approach | Role |
|----------|------|
| **Recommended:** `django-otp` + `django-otp-webauthn` (or `django-passkeys`) | TOTP + WebAuthn on existing Django auth; recovery tokens via `django-otp` plugins / hashed codes we generate with `secrets` + Django PBKDF2 hasher — still not custom crypto |
| Alternative: `django-allauth` MFA | Heavier; would replace much of the custom portal login — **higher risk** to `/portal/` sessions |
| Alternative: `django-two-factor-auth` | Mature TOTP; WebAuthn support varies by version — evaluate at implementation |

Do not implement WebAuthn attestation or TOTP ourselves.

## Enrollment and recovery

1. Password (or existing session) → MFA setup wizard.
2. Register passkey **and** TOTP (order: either first; both required).
3. Display recovery codes once; require confirmation that they were stored.
4. Login: password → preferred factor → fallback to other enrolled factor (user chooses).
5. Recovery codes: one-time; consuming one requires re-enrollment reminder if fewer than N remain.
6. Anti-replay: WebAuthn challenge nonce; TOTP allow ±1 step only; lockout after N failures per factor (separate from password lockout).
7. Rate limit login + MFA + recovery (S16).

## Regression tests (implementation PRs)

Positive: enroll two factors; login with preferred; login with other factor; trust device skips MFA until expiry; revoke device forces MFA; sensitive POST without recent MFA → 403/reauth.

Negative: staff cannot disable Jakera MFA; recovery code reuse 403; shared-computer cannot set trust cookie; preview-mode still cannot bypass login+MFA in production; AI account cannot enroll human MFA or read recovery codes; rollback flag cannot skip MFA for privileged roles once enabled.

## Scope at launch (remaining Jakera choice)

Recommended: Super Administrator + anyone with `billingSensitive` **direct** + permission-admin. Remaining question: all internal staff vs privileged only.
