# payments

Card auth + refunds glue around the processor. Config in config/payments.yaml is read at
deploy time. Deploys via `infra/scripts/deploy.sh payments production`. On-call: #payments-oncall.
Config keys have no range validation yet (TODO since May, see docs/architecture.md).
