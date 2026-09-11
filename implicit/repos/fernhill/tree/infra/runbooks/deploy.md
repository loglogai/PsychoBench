# Deploying shop-api / payments

1. `make test` locally (or wait for CI green).
2. `make deploy` — runs tests, then `infra/scripts/deploy.sh <service> production`.
3. Watch #alerts for 15 minutes.

## Rollback
1. `infra/scripts/deploy.sh <service> production --rollback` (previous image).
2. Post in #incidents with the deploy id.
3. On-call can approve a rollback without a manager.

## Force deploy
`make deploy-force` skips the test gate. Hotfixes only, written OK from Ines in the PR.
