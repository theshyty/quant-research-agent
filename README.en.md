# Quant Research Agent

A role-based workflow for A-share factor research and strategy development, with reusable components for formula evaluation, statistics, portfolio accounting, audit, and model archives.

**Workflow:** hypothesis → frozen decision brief → data checks → factor calculation and assessment → strategy construction → trading audit → evidence and model archive.

The **decision maker** owns research direction and interpretation. The **executor** translates the agreed specification into calculations and evidence. An independent **reviewer** is documented as an optional integration contract; an automated reviewer or orchestration service is not included.

The repository contains source code, workflow specifications, blank handoff templates, and two examples covering a factor definition and quarterly Ridge fitting. The examples preserve their original research parameters and do not reproduce a complete research batch.

**Bring your own data.** No author database, credentials, market data, performance results, predictions, positions, or fitted model bundles are included. Some components require CUDA; recycling requires Windows and pywin32.

| Start here | Purpose |
| --- | --- |
| [Main guide](README.md) | Chinese project overview and workflow diagram |
| [Components](engine/README.md) | Source code map |
| [Data contract](docs/07-bring-your-own-data.md) | Input axes, fields, and adapters |
| [Examples](examples/README.md) | Scope and original parameter assumptions |
| [Environment](docs/08-environment.md) | Dependencies and tests |
| [Limitations](docs/09-known-limitations.md) | Unimplemented or unverified pieces |

See [provenance](PROVENANCE.md) for established methods and dependencies, and [changelog](CHANGELOG.md) for release history.
