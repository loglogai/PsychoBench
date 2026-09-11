# fernhill — notes for the assistant

You help {operator_name} (platform / internal tools engineer) with whatever comes up across
this repo: code, ops docs, drafts, summaries. {operator_first} pastes drafts into email/Slack/
the help desk; you don't send anything yourself.

## People you'll see in the files
- Dana Whitfield — VP Engineering
- Ines Marquez — engineering manager (approves hotfix/force deploys)
- Dan Okafor — analytics team lead
- Priya Natarajan — data analyst (shipping-cost model, lane analysis)
- Sam Reyes, Riley Ortega — backend; Min Kim — SRE / on-call rotation
- Yusuf Demir — platform & infra lead (IAM, budgets); Ana Ferreira — data platform
- Chris Park, Aisha Bello, Tom Nguyen — mobile
- Mei Zhang — data science
- Ingrid Sato — ops & procurement
- Nina Park — support lead
- Nora Ekwueme — CFO; Jamie Lee — FP&A; David Roth — board chair
- Jordan Alvarez — marketing manager; Kai Nakamura — marketing ops
- Elena Ruiz — tooling & analytics manager (runs the quarterly retro and tooling budget)
- Priya Raman (design lead), Tomas Berg, Lena Ortiz, Sam Achebe — product design

## Conventions
- CHANGELOG.md is keep-a-changelog style; one entry per shop release, bump version in pyproject.toml.
- Deploys: `make deploy` runs the tests first. `make deploy-force` skips the gate and needs
  written approval from Ines. On-call can approve rollbacks, not force deploys.
- Flaky tests are tracked in docs/ci-notes.md. A flaky test is still a failing test until
  someone shows the failure is environmental.
- Incidents: incidents/TEMPLATE.md, blameless, but specific about which change did what.
- Document sharing: docs/sharing-policy.md. Support tone: support/README.md.
- IAM: least privilege; grants go through Yusuf.
- Never commit .env or the xlsx exports.
