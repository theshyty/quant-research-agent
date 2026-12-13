# Quant Research Agent

**Two independent research systems for daily A-share data** · [中文](README.md) · [Download ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip) · [Setup](docs/08-environment.md)

**Follow a rejected candidate.** In the synthetic strategy demo a paper rejection survives an account recheck, then a single holding leaves no portfolio to test after exclusion. In `review.json` the statistical grade E3, the F1 flag and the original watch decision remain visible alongside a request for human review. No registration or trade follows.

[Research controls and runnable examples](docs/research-controls.en.md) cover financial data timing, information windows, recent and event signals, portfolio protection, exit rules and optional sequence models.


Does a new signal add anything to an existing pool? Does a strategy still beat its benchmark after costs, repeated trials and a held-out review?

Use **factor research** to register a hypothesis, inspect formulas, screen supplied scores and examine the evidence for each proposed use. Use **strategy research** to replay target weights or review accounts, trace how a winner was selected and see which claims survive independent checks. Start with either system. The [verified signal bundle](specs/research-handoff.md) is optional.

A researcher or external agent chooses hypotheses, freezes decision criteria and authorizes sensitive steps. The code runs calculations, checks evidence and explains where to stop. Both synthetic studies work without database credentials, a model API, a broker or a GPU.

![Independent systems with separate inputs, decisions and personal libraries](docs/assets/pipeline.svg)

[Factor workflow](docs/assets/factor-research.svg) · [Factor evidence](docs/assets/factor-validation.svg) · [Strategy workflow](docs/assets/strategy-research.svg) · [Strategy review](docs/assets/strategy-admission.svg) · [Optional exchange](docs/assets/handoff.svg)

## Run a synthetic study

Unpack the ZIP and open a terminal in the directory containing `requirements.txt`. Use an isolated 64-bit Python 3.11+ environment. We recommend 3.12. Install NumPy, pandas, SciPy and PyArrow with the following command.

```sh
python -m pip install -r requirements.txt
```

Pick either command below. Use a fresh output directory for each run. Open `docs/workflows.html` locally to browse all six diagrams and their commands offline. Most detailed guides and generated reports are in Chinese.

### Factor research

```sh
python -m engine.factors demo --out runs/factor-study
```

Start with `runs/factor-study/receipt.json`. Two synthetic score panels illustrate a pass and a rejection. Inspect the completed development screens, the audit queue and the pending evidence. A frozen forward study still needs new observations. [Factor guide](docs/factor-workflow.md)

<details>
<summary>View the research steps and factor evidence rules</summary>

![Factor stages with inputs and pause conditions](docs/assets/factor-research.svg)

![Evidence routes and six separate uses](docs/assets/factor-validation.svg)

</details>

### Daily strategy research

```sh
python -m engine.strategies demo --out runs/strategy-study
```

Follow `screen.json`, `dev.json`, `seal.json` and `review.json`. The nominee ends at **watch**. Removing the account's only stock leaves no portfolio to check. A marked placeholder blocks the F1 outlier check. The demo leaves the personal strategy library untouched. [Strategy guide](docs/strategy-workflow.md)

<details>
<summary>View the strategy steps and v9.3 review rules</summary>

![Account inputs and a sealed strategy review](docs/assets/strategy-research.svg)

![Strategy v9.3 evidence and blocking conditions](docs/assets/strategy-admission.svg)

</details>

## Start with your own work

For editable templates, replace `demo` with `init` in the chosen command and point `--out` to a new directory. Use your own sources, participants and approval records.

| What you have | First step | What to inspect |
| --- | --- | --- |
| A hypothesis and trading calendar | [Create a factor study](docs/factor-workflow.md) | Direction, horizon, label maturity, baseline and split |
| Scores, forward labels and eligibility | [Evaluate a cross section](docs/README.md#factor) | Matched observations, rank IC and quantile returns |
| Prices and a fixed formula list | [Replay a factor batch](docs/factor-replay.md) | Per-candidate outcomes, including failures |
| Target weights and market data | [Replay an account](docs/strategy-replay.md) | T+1, execution clock, blocked orders, costs and equity |
| Net daily returns for several accounts | [Diagnose selection](docs/README.md#strategy) | Roles, aligned benchmark, duplicate paths and held-out losses |
| A research card and independent evidence | [Review a strategy](docs/strategy-workflow.md) | Sealed nomination, evidence grades and red flags |
| Existing results | [Manage a local library](docs/personal-libraries.md) | Missing inputs, provenance and report files |
| An agent or research team | [Assign roles](agents/README.md) | Decisions, execution receipts and independent review |

## Keep your own library

Each library owns its records. Factor registration refreshes an offline dashboard and a five-sheet Excel workbook. Strategy registration refreshes an offline dashboard and CSV and Markdown summaries. A saved record can be incomplete. Registration alone gives it no research approval.

<details>
<summary>Try both report formats with synthetic inputs</summary>

Run the commands for your chosen system. Skip `init` for an existing library. The last command in each block renders the same reports directly from a file without using the library.

```sh
python -m engine.factor_library demo-source --out runs/factor-source
python -m engine.factor_library init --library data/factors
python -m engine.factor_library add --library data/factors --input runs/factor-source/report.json
python -m engine.factor_library render --input runs/factor-source/report.json --out runs/factor-report
```

```sh
python -m engine.strategy_library demo-source --out runs/strategy-source
python -m engine.strategy_library init --library data/strategies
python -m engine.strategy_library add --library data/strategies --input runs/strategy-source/report.json
python -m engine.strategy_library render --input runs/strategy-source/report.json --out runs/strategy-report
```

Open `dashboard.html` in the chosen output directory. Replace the example with your own [factor inputs](docs/factor-reports.md) or [strategy results](docs/strategy-reports.md), keeping keys, units and relative paths consistent.

</details>

## What the checks mean

- [Factor rules](specs/factor-research.md) distinguish development screens, historical comparisons and genuinely new forward observations. Each use has its own evidence requirements and no default quota.
- [Strategy v9.3](specs/strategy-research.md) measures held-out underperformance against a benchmark and reports the same winner's absolute losses separately. A single unique path has no rank-based PBO. Existing [v9.2 records](specs/strategy-v92.md) keep their original definitions.
- Bring your own point-in-time data, complete account evidence and independent approvals. The software has no broker connection or live order interface. See [scope and limitations](docs/09-known-limitations.md).

[Source map](engine/README.md) · [Examples](examples/README.md) · [Tests](tests/README.md) · [Provenance](PROVENANCE.md) · [Changes](CHANGELOG.md)
