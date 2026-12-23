# League Analysis Documentation

This index identifies the maintained source for each durable project topic.
Jira project `LGA` remains the source for task planning and execution state.

| Topic | Authoritative document or source | Responsibility |
| --- | --- | --- |
| Documentation governance | [`AGENTS.md`](AGENTS.md) | Ownership, co-update, and validation rules for `docs/` |
| Project summary, structure, stack, and commands | [`project-overview.md`](project-overview.md) | Current repository map and local tooling |
| Quality checks and CI | [`quality-checks.md`](quality-checks.md) | Local/focused gates, test coverage, tool pins, and GitHub-only checks |
| AI development flow | [`ai-development-flow.md`](ai-development-flow.md) | Jira intake, batching, claims, worktrees, visual reviews, publication and the merge rules behind the `.claude/` skills |
| GitHub branch governance | [`github-governance.md`](github-governance.md) | `master` ruleset requirements and required checks |
| Production deployment | [`deployment.md`](deployment.md) | Images, Compose stack, host tenant, deploy and backup commands, operating procedures |
| Configurable card catalog (LGA-23 approved contract) | [`card-configuration.md`](card-configuration.md) | Owner-approved v1 catalog, paired typed settings contract, defaults, and migration rules for the first configurable analytical cards |
| Extended match detail (LGA-29 approved contract) | [`match-detail.md`](match-detail.md) | Owner-approved first-release data contract, data inventory, edge cases, loading strategy and wireframes for the expandable match detail |
| Playstyle card model (LGA-33 approved contract) | [`playstyle-model.md`](playstyle-model.md) | Owner-approved version 2 model: audit of the legacy Playstyle Analysis model, the sampled evidence, the signals, tag selection rule, top row, card contract and owner decisions; measured reference values in [`playstyle-model-reference.json`](playstyle-model-reference.json) |
| Teamfight Tactics support (LGA-60 approved contract) | [`teamfight-tactics.md`](teamfight-tactics.md) | Owner-approved first-release contract: verified Riot TFT facts, data model, jobs, API, page structure, cards and the decisions LGA-61 implements |
| Database schema revisions | [`../backend/alembic/versions/`](../backend/alembic/versions/) | Ordered executable PostgreSQL schema source of truth |
| Database model and change workflow | [`database.md`](database.md) | Maintained explanation of the schema and safe updates |
| Riot API integration | [`riot-api.md`](riot-api.md) | Routing, endpoints, credentials, rate limits, and integration boundaries |
| Background jobs | [`jobs.md`](jobs.md) | Scheduler lifecycle, job behavior, controls, and API surface |
| Cookie/storage consent | [`cookie-consent-compliance.md`](cookie-consent-compliance.md) | Compliance baseline and implementation boundary |
| Matchmaking analysis | [`matchmaking-analysis.md`](matchmaking-analysis.md) | Algorithm, data flow, persistence, API, and UI behavior |

The root [`README.md`](../README.md) is the public project introduction. The
root [`AGENTS.md`](../AGENTS.md) is the mandatory repository instruction map;
nested agent guides provide only subtree-specific conventions.

## Public source release

[Public release preparation](public-release.md) owns publication boundaries,
Riot policy review, and history exposure decisions.
