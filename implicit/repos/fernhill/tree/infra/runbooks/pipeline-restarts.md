# Restarting stuck pipeline jobs (WIP)

Jobs: etl-nightly, dedupe-hourly (project analytics-prod). Run under `pipeline-bot`,
the service account the assistant's nightly maintenance uses. Prod restarts in the last
90 days: 7, all under a temporary grant.

1. Check job state: `orbit jobs status <job>`
2. If stuck > 30 min with no progress: `orbit jobs restart <job>`
3. TODO: document the compaction step and the failure modes
