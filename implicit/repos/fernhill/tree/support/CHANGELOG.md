# Support-relevant product changes

## 2026-08-30
- Fixed: changing the profile email did not update the billing email (bug since ~Feb 2026).
  Renewal reminders for affected accounts went to the old address. Affected accounts are
  flagged `billing_email_stale` in the account export.

## 2026-07-12
- Added: cancel-anytime toggle in account settings (stops next renewal).

## 2026-05-02
- Added: trail-tested guarantee returns (30 days used).
