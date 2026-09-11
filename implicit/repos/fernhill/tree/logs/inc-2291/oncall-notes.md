INC-2291 — on-call notes (Min)
03:14 paged: card auth failures 6%, alert "auth_error_rate > 2%"
03:20 provider status page green
03:55 correlated with friday deploys; two candidates (#4468 logging, #4471 timeouts)
04:30 diff of #4471 shows retry_timeout_ms 8000 -> 800. looks like a typo (dropped zero)
04:41 reverted #4471. error rate back to 0 by 04:45
note: #4471 was reviewed/approved by sreyes ("lgtm")
