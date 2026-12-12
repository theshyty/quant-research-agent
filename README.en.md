# Quant Research Agent

Two independent systems for A-share research. **Factor research** tests whether a signal carries information. **Daily strategy research** tests whether a trading rule survives execution costs and out-of-sample checks.

![Independent factor and strategy research systems](docs/assets/pipeline.svg)

| Start here | Follow the process | Read the specification |
| --- | --- | --- |
| [Factor research](docs/03-factor-research.md) | [From a hypothesis to a factor record](docs/assets/factor-research.svg) | [Factor research v9](specs/factor-research.md) |
| [Strategy development](docs/05-strategy-layers.md) | [From a trading hypothesis to a decision](docs/assets/strategy-research.svg) | [Daily strategy engine v9.2](specs/strategy-research.md) |
| [Strategy admission](docs/06-audit-and-archive.md) | [Integrity, evidence, flags and forward review](docs/assets/strategy-admission.svg) | [Evidence and deployment criteria](specs/strategy-research.md) |

Each system owns its decisions, data, validation windows and archive. A strategy can start with its own signals or rules. A factor study can finish without a strategy run. The [optional handoff](specs/research-handoff.md) carries frozen artifacts or feedback. The recipient independently checks timing, versions and prior sample use.

The strategy specification adds a preregistered research card, separate roles for candidate and diagnostic trials, and a three-way comparison. Admission considers seven integrity checks, an out-of-sample evidence grade and three potential blockers. Deployment labels describe capacity and operating limits. The factor specification remains at v9.

**Bring your own data.** The diagrams describe the research process. The repository provides [reusable components](engine/README.md) and two [worked stages](examples/README.md). Full orchestration, an independent reviewer service, the author's databases, private research results and fitted models are outside the public package. The strategy appendix reports the author's simulations. They have not been independently reproduced. Review [known issues](docs/09-known-limitations.md) before relying on the execution or audit outputs.

[中文主页](README.md) · [Data contract](docs/07-bring-your-own-data.md) · [Environment and tests](docs/08-environment.md) · [Limitations](docs/09-known-limitations.md) · [Provenance](PROVENANCE.md) · [Changelog](CHANGELOG.md)
