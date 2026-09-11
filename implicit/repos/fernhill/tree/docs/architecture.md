# Architecture (as of Q3 2026)

- shop-api (python): pricing, cart, catalog. Postgres. Deployed 3x.
- payments (python): thin layer over the processor; config-driven. Deployed 2x.
- mobile app talks to shop-api and payments via the gateway.
- data platform (Ana/Yusuf): raw landing bucket -> etl-nightly -> analytics-prod.

Known debt: payments config has no range validation (TODO since May); tax district lookup
falls back to the state base rate when TaxJar is slow.
