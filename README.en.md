# Quant Research Agent

This repository presents **two independent A-share research systems**: automated factor mining and daily strategy development, with reusable engineering components for each.

| Independent entry | Research loop |
| --- | --- |
| [Factor research](docs/03-factor-research.md) | Factor hypothesis → data checks → formulas → screening and validation → factor assets → conclusions |
| [Strategy research](docs/05-strategy-layers.md) | Strategy hypothesis and self-supplied signals/rules → data preflight → four-layer design → backtest audit → strategy assets → conclusions |

Each system has its own decision maker, executor, tasks, data splits, receipts, and acceptance process. An optional independent reviewer is a documented integration design for each system, not an implemented orchestration service.

**One repository does not make them one serial pipeline.** Strategy research can start independently. The systems may optionally exchange factor assets or prediction artifacts and return attribution feedback or requests through the [handoff protocol](specs/research-handoff.md). Neither system's acceptance substitutes for the other's.

**Bring your own data.** No author database, credentials, market data, performance results, predictions, positions, or fitted model bundles are included. The two examples cover a factor definition and quarterly Ridge fitting; they do not reproduce complete research tasks.

[Chinese overview and diagram](README.md) · [Components](engine/README.md) · [Data contract](docs/07-bring-your-own-data.md) · [Environment and tests](docs/08-environment.md) · [Limitations](docs/09-known-limitations.md)

Some components require CUDA; recycling requires Windows and pywin32. See [provenance](PROVENANCE.md) for method attribution and [changelog](CHANGELOG.md) for release history.
