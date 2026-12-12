"""重建六份英文流程图。在任意目录运行本文件，仅需 Python 标准库。"""
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
NAVY, INK, MUTED = "#12283e", "#102c43", "#405873"
TEAL, BLUE, AMBER, VIOLET = "#00766a", "#3157b8", "#98520b", "#6948a5"
LIGHT = {TEAL: "#def5ee", BLUE: "#e6eeff", AMBER: "#fff2d9", VIOLET: "#f0eaff"}
LINE, PAPER = "#b6c6d5", "#f4f7fa"


class Diagram:
    """保持文本可选。连线按节点边缘布置，缩放后仍保留各自的标记。"""

    def __init__(self, number, title, subtitle, height):
        self.height = height
        self.items = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1120 {height}" width="1120" height="{height}" role="img" aria-labelledby="title desc">',
            f'<title id="title">{escape(title)}</title><desc id="desc">{escape(subtitle)}</desc>',
            '<defs>',
        ]
        for c in [MUTED, TEAL, BLUE, AMBER, VIOLET]:
            self.items.append(f'<marker id="m{c[1:]}" markerUnits="userSpaceOnUse" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto"><path d="M 0 0 L 10 5 L 0 10 Z" fill="{c}"/></marker>')
        self.items += ['</defs>', '<g font-family="Arial, Helvetica, sans-serif">']
        self.rect(0, 0, 1120, height, PAPER, 0)
        self.rect(0, 0, 1120, 121, NAVY, 0)
        self.rect(0, 0, 9, 121, "#45dcc0", 0)
        self.label(36, 30, "QUANT RESEARCH AGENT", 14, "#79ebd6", 700, tracking=2)
        self.label(1084, 30, f"WORKFLOW    {number:02d} / 06", 14, "#c0d2ed", 700, "end", tracking=1)
        self.label(35, 69, title, 31, "white", 700)
        self.label(36, 100, subtitle, 17, "#d8e4f4")

    def rect(self, x, y, w, h, fill="white", radius=10, stroke="none"):
        self.items.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}" stroke="{stroke}" stroke-width="1.4"/>')

    def label(self, x, y, text, size=17, color=INK, weight=400, align="start", tracking=0):
        self.items.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" font-weight="{weight}" letter-spacing="{tracking}" fill="{color}">{escape(text)}</text>')

    def edge(self, points, color=MUTED, dash=False):
        coords = " ".join(f"{x},{y}" for x, y in points)
        style = ' stroke-dasharray="6 5"' if dash else ''
        self.items.append(f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round" marker-end="url(#m{color[1:]})"{style}/>')

    def node(self, x, y, w, h, tag, title, body, color, tinted=False):
        self.rect(x, y, w, h, LIGHT[color] if tinted else "white", 11, color if tinted else LINE)
        self.label(x + 18, y + 25, tag, 13, color, 700, tracking=1)
        self.label(x + 18, y + 52, title, 20, INK, 700)
        for i, t in enumerate(body):
            self.label(x + 18, y + 78 + i * 22, t, 16, MUTED)

    def save(self, name, foot):
        self.rect(32, self.height-47, 1056, 1, LINE, 0)
        self.label(32, self.height-19, foot, 15, MUTED)
        self.items.append("</g></svg>")
        (OUT / (name + ".svg")).write_text("\n".join(self.items) + "\n", encoding="utf-8", newline="\n")


def overview():
    d = Diagram(1, "Two independent research systems",
                "Start on either side. Both accept your own data and can run an offline synthetic study.", 895)
    lanes = [
        (32, TEAL, "Factor research", "engine.factors", [
            ("01   /   DEFINE", "Freeze a testable signal", "Direction, holding horizon, trading calendar and splits"),
            ("02   /   SCREEN", "Measure predictive power", "Formula checks, mature labels, Rank IC and review sampling"),
            ("03   /   VERIFY", "Compare against the existing pool", "Paired net gains, shared exposures and evidence by use"),
            ("04   /   KEEP", "Personal factor library", "Six usage lists, an offline dashboard and a five-sheet workbook"),
        ]),
        (576, BLUE, "Daily strategy research", "engine.strategies", [
            ("01   /   REGISTER", "Fix the hypothesis and budget", "Candidate roles, baseline, dates and falsifiable predictions"),
            ("02   /   SIMULATE", "Reconcile trading constraints", "Eligibility, fills, costs, unfilled orders and account returns"),
            ("03   /   REVIEW", "Select, seal and recheck", "Excess returns, independence, holdout risk and red flags"),
            ("04   /   KEEP", "Personal strategy library", "Account windows, an offline dashboard and CSV / Markdown"),
        ]),
    ]
    for x, color, title, cmd, steps in lanes:
        d.rect(x, 146, 512, 53, color)
        d.label(x + 20, 180, title, 21, "white", 700)
        d.label(x + 493, 179, cmd, 16, "white", 400, "end")
        for i, (tag, heading, line) in enumerate(steps):
            y = 221 + 123 * i
            d.edge([(x+256, y-22), (x+256, y-2)], color)
            d.node(x, y, 512, 101, tag, heading, [line], color, i == 3)
    d.rect(32, 720, 1056, 103, "white", 11, VIOLET)
    d.label(52, 746, "OPTIONAL SIGNAL EXCHANGE", 13, VIOLET, 700, tracking=1)
    for x, text in [(52, "Predictions + manifest"), (439, "Verify timing and scope"), (854, "Strategy replay")]:
        d.label(x, 780, text, 20, INK, 700)
    d.edge([(299,773),(414,773)], VIOLET, True)
    d.edge([(708,773),(828,773)], VIOLET, True)
    d.label(52, 807, "Only a user-supplied, verified bundle crosses between systems. No shared database is required.", 16, MUTED)
    d.save("pipeline", "People or external agents choose hypotheses and approvals. The tools validate inputs, run checks and preserve evidence.")


# 中间列标明当前步骤的可运行入口，右侧说明没有证据时的处理。
def lifecycle(number, filename, title, subtitle, rows, color, footer):
    d = Diagram(number, title, subtitle, 1112)
    for x, t in [(34, "STAGE"), (250, "ACTION AND EVIDENCE"), (817, "IF BLOCKED")]:
        d.label(x, 157, t, 14, MUTED, 700, tracking=1)
    for i, (stage, detail, tag, action, a, b, hold, h1, h2) in enumerate(rows):
        y = 174 + 149 * i
        d.rect(32, y, 194, 121, LIGHT[color], 10)
        d.label(49, y+30, f"0{i+1}", 16, color, 700)
        d.label(49, y+67, stage, 20, INK, 700)
        d.label(49, y+94, detail, 16, MUTED)
        d.node(250, y, 522, 121, tag, action, [a, b], color)
        d.edge([(772, y+60),(811, y+60)], AMBER, True)
        d.node(814, y, 274, 121, "CHECK", hold, [h1, h2], AMBER, True)
        if i < len(rows)-1:
            d.edge([(511,y+121),(511,y+147)], color)
    d.save(filename, footer)


def factors():
    lifecycle(2, "factor-research", "Factor research from hypothesis to review",
              "Follow the center path when the evidence is ready. Each amber branch explains when to pause.", [
        ("Research plan", "Decision maker", "INIT   /   REGISTRY FOLDS", "Lock direction, horizon and sample boundaries",
         "Use a trading calendar and a versioned split plan.", "Expand rolling, expanding or explicitly dated folds.",
         "Fix the split", "Respect label maturity and", "the longest embargo."),
        ("Expression", "Candidate file", "STRUCTURE", "Inspect the formula before scoring",
         "Check operators, windows, tree depth and node count.", "Compare the structure with supplied reference formulas.",
         "Review similarity", "No reference set means", "duplicates are unchecked."),
        ("Development", "Train and Dev", "SCREEN   /   AUDIT DRAW   /   AUDIT ESTIMATE", "Screen candidates and audit missed signals",
         "Track data access separately from completed results.", "Sample accepted and rejected strata on reserved dates.",
         "Keep incomplete runs", "A failed screen cannot", "justify a test request."),
        ("Validation", "Approved evidence", "PREPARE   /   DIAGNOSE", "Freeze a baseline and request review",
         "Bind candidates, fold, rules and screen fingerprints.", "Compare additions and replacements after costs.",
         "Hold for review", "A draft has no authority", "to open a test window."),
        ("Use and status", "Reviewer decision", "ADMISSION   /   FACTOR LIBRARY", "Evaluate rules for the declared purpose",
         "Separate ranking, risk, crowding and regime evidence.", "Derive each use list from eligible, distinct members.",
         "Leave gaps visible", "Missing evidence cannot", "create a recommendation."),
        ("Forward check", "Fresh observations", "REGISTRY FREEZE   /   SIGNALS   /   OPEN   /   CLOSE", "Record signals before outcomes mature",
         "Freeze the full set of arms and the intended reveal date.", "Append daily receipts and review the full window once.",
         "Wait for new data", "A reused historical fold", "remains a diagnostic."),
    ], TEAL, "Personal records retain their declared status. A verified signal bundle is optional and requires a separate export.")


def strategies():
    lifecycle(4, "strategy-research", "Daily strategy research and execution",
              "The workflow checks evidence supplied by the researcher. The synthetic demo provides its own example account.", [
        ("Registration", "Decision maker", "INIT   /   REGISTER", "Freeze one family of trials",
         "Define the mechanism, predictions and stop conditions.", "Lock roles, priority, budget and the comparison metric.",
         "Complete the card", "Missing choices must be", "fixed before screening."),
        ("Account", "User inputs", "STRATEGY REPLAY OR YOUR OWN SIMULATOR", "Construct a time-consistent account",
         "Universe, entry, exit and risk run on declared clocks.", "Record blocked orders, fees, holdings and daily returns.",
         "Check execution", "Do not infer a fill from a", "later price or quote."),
        ("Development", "Dev data only", "SCREEN   /   DEV     ·     D1 AND D2", "Sample paper results and audit actual returns",
         "Keep the candidate, baseline and diagnostic roles separate.", "Deduplicate paths and check excess returns on held-out days.",
         "Record the reason", "Distinguish untested arms", "from failed accounts."),
        ("Selection", "Before Test", "DEV   /   SEAL     ·     D3", "Check the queue and seal a nominee",
         "New ideas face peers and incumbents on the same dates.", "Keep replacements and portfolio additions in separate queues.",
         "Do not open Test", "Resolve conflicts, missing", "peers or exhausted budget."),
        ("Review", "Sealed evidence", "REVIEW   /   OPTIONAL FORWARD CHECK", "Recompute the registered evidence",
         "Verify hashes, continuous Test returns and benchmark levels.", "Check predictions, comparison, evidence grade and flags.",
         "Keep all blockers", "Incomplete or altered inputs", "stop the affected review."),
        ("Archive", "User decision", "STRATEGY LIBRARY   /   REPORTS", "Record results, including unsuccessful trials",
         "Separate review eligibility, registration and independence.", "Export account views, CSV and Markdown from supplied data.",
         "Restrict claims", "Missing stress tests leave", "capacity labels unverified."),
    ], BLUE, "Review does not write to a production bank or place trades. The user decides whether to register a personal result.")

def factor_validation():
    d = Diagram(3, "What qualifies a factor for review?",
                "A common input contract leads to four evidence routes. Each role has its own tests and exclusions.", 1050)
    d.node(32, 149, 1056, 100, "FROZEN INPUTS", "Match the plan, observations and direction",
           ["Candidate ID, primary horizon, score direction, fold, baseline members, benchmark, units and evidence hashes"], TEAL, True)
    centers = [157, 425, 693, 961]
    d.edge([(560,249),(560,275)], TEAL)
    for x, center, tag, title, lines in zip([32,300,568,836], centers,
            ["ALPHA RANK", "RISK CONTROL", "CROWDING", "MARKET REGIME"],
            ["Long-side value", "Downside protection", "Overheating risk", "Observable states"],
            [
                ["Stability and residual IR", "Long-only excess returns", "Persistent or conditional", "support across windows"],
                ["Tail or volatility evidence", "Drawdown after exclusion", "Net portfolio improvement", "Overlap with risk peers"],
                ["Tail warning or modifier", "Conditional differences", "Out-of-sample replication", "Effect on the target"],
                ["Known before execution", "State separation in Test", "Switching frequency", "Three-arm comparison"],
            ]):
        d.edge([(560,275),(center,275),(center,304)], TEAL)
        d.node(x, 306, 252, 168, tag, title, lines, TEAL)
        d.edge([(center,474),(center,505),(560,505),(560,530)], TEAL)
    d.node(32,532,683,119,"PAIRED DIAGNOSTICS", "Measure the change against the same baseline",
           ["Align the universe, dates, holding clock and fees.", "Separate addition, actual replacement and shared style exposure."], TEAL)
    d.node(761,532,327,119,"INSUFFICIENT EVIDENCE", "Return for clarification",
           ["No shared sample or comparable", "net return series means no claim."], AMBER, True)
    d.edge([(715,591),(758,591)], AMBER, True)
    d.edge([(364,651),(364,687)], TEAL)
    d.node(32,689,683,117,"MECHANICAL CHECK + EXPLICIT REVIEW", "Keep rule results and approval separate",
           ["Check the declared track against the frozen evidence.", "Eligibility for each use also depends on its role and exclusions."], TEAL)
    d.node(761,689,327,117,"REVIEW PENDING", "Preserve the record",
           ["A definition or partial study can", "appear in the library with gaps."], AMBER, True)
    d.edge([(715,748),(758,748)], AMBER, True)
    d.edge([(364,806),(364,849)], TEAL)
    d.node(32,851,1056,119,"SIX USE LISTS    /    NO FIXED SIZE", "Ranking   ·   Tree features   ·   Risk filters   ·   Crowding filters   ·   Regime controls   ·   Conditional scores",
           ["Apply cluster and correlation checks within each use. Respect the user's explicit maximum, if any.",
            "Only eligible scores get linear weights. An inactive or unknown condition carries zero weight."], TEAL, True)
    d.save("factor-validation", "Forward validation is a separate claim. A prior sample can explain a result but cannot become new data.")


def strategy_admission():
    d = Diagram(5, "From trial selection to a review decision",
                "Strategy v9.3   /   The same winning path is measured against the benchmark and against zero.", 1195)
    stages = [
        ("D1 TO D3   /   DEVELOPMENT", "Is there an eligible nominee?",
         "Freeze roles. Deduplicate identical paths and retain aliases.",
         "New ideas also need a same-window check against peers.",
         "Return to development", "Keep the failed or missing arms in the", "record. Preserve the holdout budget."),
        ("F2   /   SELECTION RISK", "Does the selected path lose its edge?",
         "Rank by excess IR on selection blocks. Check the winner",
         "on held-out blocks. Report absolute losses separately.",
         "Relative failure at or above 30%", "Flag F2. A single path still gets a holdout", "check, with no ranking PBO."),
        ("H1 TO H7   /   INTEGRITY", "Can the researcher verify the account?",
         "Check time boundaries, ST, delistings and unquoted holdings.",
         "Reconcile the ledger, frozen inputs, models and test usage.",
         "Suspend the affected review", "User-supplied checks cannot prove their", "own origin. Inspect the source records."),
        ("P AND C   /   PREDICTIONS AND COMPARISONS", "Does the mechanism survive its checks?",
         "Count missing predictions in the denominator. Require more",
         "than half to hold. Compare challengers under the fixed metric.",
         "Retain the baseline", "Report failed and uncertain comparisons.", "Do not switch the metric after Test."),
        ("U AND E   /   INDEPENDENT EVIDENCE", "Do both statistical checks pass?",
         "Use continuous Test and eligible historical or forward segments.",
         "Compute segmented HAC t and DSR with max(N_test, N_eff).",
         "E0 closes the study", "E1 remains on watch. E2 requires a", "declared mechanism. E2 and E3 proceed."),
        ("F1 TO F3   /   RED FLAGS", "Check every remaining blocker",
         "Check extreme concentration, the development result and",
         "historical reversal. Record when an era could not be tested.",
         "At most a watch decision", "List all flags. A missing historical test", "cannot count as a pass."),
    ]
    for i,(tag,title,a,b,stop,c,e) in enumerate(stages):
        y=148+145*i
        d.node(32,y,620,118,tag,title,[a,b],BLUE)
        d.edge([(652,y+59),(712,y+59)],AMBER,True)
        d.node(715,y,373,118,"IF BLOCKED",stop,[c,e],AMBER,True)
        d.edge([(342,y+118),(342,y+143)],BLUE)
    d.rect(32, 1018, 1056, 105, LIGHT[BLUE], 11, BLUE)
    d.label(51, 1043, "ELIGIBLE FOR REVIEW   /   THREE FURTHER DECISIONS", 13, BLUE, 700, tracking=1)
    for x, title, description in [
        (51, "R  ·  Registration", "Verify the source package."),
        (379, "I  ·  Independent count", "Check for distinct risk drivers."),
        (710, "L  ·  Account suitability", "Require measured account evidence."),
    ]:
        d.label(x, 1073, title, 20, INK, 700)
        d.label(x, 1099, description, 16, MUTED)
    d.save("strategy-admission", "The decision table defines the thresholds. Human review, formal registration and capital allocation remain separate.")


def exchange():
    d = Diagram(6, "Optional exchange of frozen predictions",
                "Use this route only when a strategy needs a signal from another study. Each side keeps its own data.", 913)
    d.node(32,151,490,119,"PRODUCER   /   YOUR OWN RESEARCH", "Prepare point-in-time scores",
           ["Signal date, asset or scope, horizon and oriented score.", "Include the first time each observation can be used."],TEAL)
    d.node(598,151,490,119,"PRODUCER   /   SUPPLIED METADATA", "Define the evidence boundary",
           ["Specify view identity, declared purpose and seen dates.", "Record the delivery ID and its data fingerprint."],TEAL)
    d.edge([(277,270),(277,294),(560,294),(560,317)],TEAL)
    d.edge([(843,270),(843,294),(560,294),(560,317)],TEAL)
    d.node(32,319,1056,98,"ENGINE.HANDOFF   /   PACK", "Write one portable bundle",
           ["manifest.json  +  predictions.parquet      ·      float32 scores      ·      Zstandard compression      ·      file fingerprint"],VIOLET,True)
    d.edge([(359,417),(359,451)],VIOLET)
    d.node(32,453,650,116,"RECEIVER   /   VERIFY AND READ", "Match the task to the frozen inputs",
           ["Check digest, schema, purpose, horizon and data version.", "Compare seen dates with any proposed independent test."],VIOLET)
    d.edge([(682,510),(732,510)],AMBER,True)
    d.node(735,453,353,116,"MISMATCH", "Reject or restrict use",
           ["A missing or overlapping history", "cannot certify an independent test."],AMBER,True)
    d.edge([(359,569),(359,604)],BLUE)
    d.node(32,606,650,116,"OPTIONAL STRATEGY REPLAY   /   DEVELOPMENT", "Check the next eligible opening time",
           ["The example maps the highest daily asset score to one target.", "Check coverage, availability time and the next session."],BLUE)
    d.edge([(682,665),(732,665)],AMBER,True)
    d.node(735,606,353,116,"UNSUPPORTED INPUT", "Stop this mapping",
           ["No stock mapping for a market signal.", "Do not trade an unavailable score."],AMBER,True)
    d.edge([(359,722),(359,753)],BLUE)
    d.node(32,755,1056,95,"ACCOUNT EVIDENCE   /   USER REVIEW", "Trace targets to fills, costs and actual holdings",
           ["Inspect signal_targets.csv and the replay receipt. Separate signal weakness from execution friction before retrying."],BLUE,True)
    d.save("handoff", "A verified bundle records provenance. It does not approve a factor, a strategy or a live order.")


if __name__ == "__main__":
    overview()
    factors()
    factor_validation()
    strategies()
    strategy_admission()
    exchange()
