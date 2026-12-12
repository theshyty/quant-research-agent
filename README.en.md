# Quant Research Agent

Two independent systems for A-share research. **Factor research** tests whether a signal carries information. **Daily strategy research** tests whether a trading rule survives execution costs and out-of-sample checks.

## Start with a single research task

[Download main](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip) and unpack it. Use Python 3.11+ with SQLite and a browser with JavaScript. From the directory containing `requirements.txt`, run `python -m pip install -r requirements.txt`. Choose either workflow.

**Factor replay** produces one computable candidate and one deliberate failure due to insufficient history.

```sh
python -m engine.factor_replay demo --out runs/factor-replay
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-replay/records.json
```

**Strategy replay** runs two candidates and a baseline on synthetic daily data. A factor bundle is optional.

```sh
python -m engine.strategy_replay demo --out runs/strategy-replay
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-replay/records.json
```

Open `dashboard.html` in the chosen library directory. Initialize each library once. For new runs use a fresh output directory. You can also [register definitions alone](docs/personal-libraries.md) with the Python standard library. The two replay commands execute one frozen task and write a receipt. A person or external agent decides what to try next. Personal records stay separate from research approval.

## Work with existing scores, returns or predictions

From the repository root, use Python 3.11+ and install the four CPU dependencies. Pick any one demo. Each writes synthetic inputs and results to a new directory. No author database, account, API key or GPU is required.

```sh
python -m pip install -r requirements.txt
python -m engine.factor_eval demo --out runs/factor-demo
python -m engine.strategy_eval demo --out runs/strategy-demo
python -m engine.handoff demo --out runs/handoff-demo
```

| Task | Replace these inputs | Inspect |
| --- | --- | --- |
| [Factor evaluation](docs/README.md#factor) | `input.csv` with signal dates, security IDs, scores and mature labels | `daily_ic.csv`, `group_counts.csv`, `summary.json` |
| [Strategy diagnostics](docs/README.md#strategy) | `trials.csv`, `roles.json` and your preregistered candidate | `report.json` for sample dates, effective trial count and selection risk |
| [Optional exchange](specs/research-handoff.md#exchange) | `predictions.csv` and `input_manifest.json` | `bundle/` and receiver checks for hashes, timing and prior sample use |

Use a fresh output path on each run. For your own inputs, see `python -m engine.factor_eval run --help`, `python -m engine.strategy_eval run --help` or `python -m engine.handoff pack --help`. A file check or a statistical grade cannot authorize research, trading or deployment.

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
