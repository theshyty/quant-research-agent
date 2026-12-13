# Quant Research Agent

**Two independent research systems for daily A-share data** · [中文](README.md) · [Download ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip) · [Setup](docs/08-environment.md)

Does a new signal add anything to an existing pool? Does a strategy still beat its benchmark after costs, repeated trials and a held-out review?

Use **factor research** to register a hypothesis, inspect formulas, screen supplied scores and examine the evidence for each proposed use. Use **strategy research** to replay target weights or review accounts, trace how a winner was selected and see which claims survive independent checks. Start with either system. The [verified signal bundle](specs/research-handoff.md) is optional.

A researcher or external agent chooses hypotheses, freezes decision criteria and authorizes sensitive steps. The code runs calculations, checks evidence and explains where to stop. Both synthetic studies work without database credentials, a model API, a broker or a GPU.

![Independent systems with separate inputs, decisions and personal libraries](docs/assets/pipeline.svg)

[Factor workflow](docs/assets/factor-research.svg) · [Factor evidence](docs/assets/factor-validation.svg) · [Strategy workflow](docs/assets/strategy-research.svg) · [Strategy review](docs/assets/strategy-admission.svg) · [Optional exchange](docs/assets/handoff.svg)

## Before you hand a research run to agents

**For a first look**, [download the ZIP](https://github.com/theshyty/quant-research-agent/archive/refs/heads/main.zip), install the dependencies below and [run a demo](#run-a-synthetic-study). The examples provide their own data. You can try them without a paper library or model credentials.

**For your own research**, pick one question and start with the inputs you already have.

| Goal | Prepare first | Guide |
| --- | --- | --- |
| Evaluate a factor | Dated stock scores, eligibility, forward returns and their maturity dates | [Factor evaluation](docs/factor-workflow.md) |
| Calculate factors | Trading calendar, historical universe, prices, volume, adjustment rules, trading status and any extra fields the formulas need | [Factor replay](docs/factor-replay.md) |
| Simulate orders | Dated target weights, executable prices, trading restrictions, costs, capital and benchmark | [Account replay](docs/strategy-replay.md) |
| Compare accounts | Aligned net daily returns, benchmark returns and the role of each account | [Strategy evaluation](docs/README.md#strategy) |

For announcements or fundamentals, record when each version first became available. A quarter-end date alone cannot establish that. See [data formats](docs/07-bring-your-own-data.md) and [research controls and runnable examples](docs/research-controls.en.md).

### Give each round a starting point

1. **Collect evidence.** For literature-driven research, start with one paper, report or public method. Write a searchable note with its source, page or equation, market, sample, mechanism, required fields and any approximation. The scripts do not automatically ingest papers.
2. **Bring a baseline.** Keep prior definitions, versions, uses, effective dates and test results. Compare factors over the same dates and stocks. Check whether adding or substituting a close relative improves the existing set. For strategies, use a simple alternative with the same execution rules.
3. **Agree on the test.** Record the expected direction, time horizon, development and held-out periods, costs and stopping rules. Decide who may inspect held-out results and approve a library entry.
4. **Assign roles.** One researcher proposes competing explanations. A second role implements formulas and checks. Return the evidence to the decision maker before the next round. Gemini and GPT or Codex are one possible pairing. You choose the models and keep the final strategy decision.

After installation, choose either command below and use a new output directory.

```sh
python -m engine.factors init --out runs/my-factor-study
python -m engine.strategies init --out runs/my-strategy-study
```

For factors, start with `candidate.json`, `view.json` and `split.json`. For strategies, start with `initial_card.json`, `plan.json` and `accounts.json`. These commands create templates. Connect your data and [assign the roles](agents/README.md) before running a study.

The repository provides research tools and evidence checks. Unattended runs require your own scheduler, agent connections, usage limits and stop conditions. Keep private data, research notes, model weights and credentials outside the repository.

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
