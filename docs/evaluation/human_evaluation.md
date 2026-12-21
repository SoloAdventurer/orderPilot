# Human evaluation and LLM-judge agreement (Cohen's kappa)

**Label definitions:** [`evals/judge/labels.md`](../../evals/judge/labels.md) · **Sample:** [`evals/human_eval/sample_v1.jsonl`](../../evals/human_eval/sample_v1.jsonl) · **Rater packet:** [`evals/human_eval/packet.md`](../../evals/human_eval/packet.md) · **Code:** `evals/judge/{sample,judge,kappa}.py` · **Tests:** `tests/test_kappa_judge.py`

## Plan

| Step | Who | Command / file | Status |
|---|---|---|---|
| 1. Draw a blind, stratified sample of 50 agent responses | Ali | `python -m evals.judge.sample` | **Done** |
| 2. Raters label independently (`resolution`, `grounded`) | Ali, Mazen (`m1`), M2 | `evals/human_eval/labels/rater_*.csv` | **Done** for Ali + Mazen (`50/50`); `rater_m2.csv` pending |
| 3. LLM judge labels the same 50 items, blind | Ali | `python -m evals.judge.judge --model deepseek-v4-pro` (+ `claude-opus-5-5`) | **Done** (`llm_judge_deepseek-v4-pro.csv`, `llm_judge_claude-opus-5-5.csv`) |
| 4. Compute kappa (humans vs humans, judge vs human majority) | Ali | `python -m evals.judge.kappa` | **Done** (`evals/results/20261218T234112Z_kappa/`) |
| 5. Review every disagreement together, record adjudicated labels | All | `evals/results/20261218T234112Z_kappa/disagreements.md` | Ready for team review |

## The sample (step 1, done)

- **50 items** from six saved dev runs covering 3 models (Sonnet 5.5, DeepSeek v4-pro, DeepSeek flash) and prompts v1–v3: DeepSeek flash v3 (16 items), DeepSeek v4-pro v2 (11), Sonnet 5.5 v1 (10), v3 (7), v2 (6). Seed 13, reproducible.
- **Stratified:** 20 automatic failures (40%) and 30 passes, spread round-robin over **36 distinct cases** in all five scenarios (13 refund, 13 cancellation, 9 tracking, 8 edge, 7 complaint). Failures are over-sampled because that is where the judge and humans are most likely to disagree; a sample of mostly easy passes would inflate kappa.
- **Blind:** raters and the judge see the customer message, the reference note from the case author, the tool results and the agent's outcome and reply. Model, prompt version and automatic score are kept in a hidden `key` field.
- **Tool results reconstructed:** older runs didn't save tool outputs, so each item's read-only calls were replayed against a freshly seeded database (deterministic seed, pinned `BUSINESS_NOW`, UTC), failed calls keep their recorded error code, and `search_policy` shows the cited policy sections. The runner now saves `evidence` with every row, so future samples won't need the replay.
- **Held-out cases are not in the sample.** All items come from the dev split.

## Organising the labelling (steps 2 and 5)

1. Each rater reads `evals/judge/labels.md` (10 minutes), then labels items HE-001 to HE-005 alone. The three compare only those five, clarify the definitions, and **don't change their labels**. Calibration items stay in the kappa (reported separately if the team prefers).
2. Each rater fills **their own** CSV from `packet.md`: `resolution` = correct/incorrect, `grounded` = yes/no, and a comment whenever they choose incorrect/no. About 45–60 minutes for 50 items.
3. Commit the three CSVs before running the judge or looking at each other's labels.
4. Run the judge, then kappa. Meet for 30 minutes to go through `disagreements.md`; record the adjudicated label and reason in that file. The original CSVs are never edited, so the reported kappa is the pre-discussion one.

## What gets reported (step 4)

`python -m evals.judge.kappa` writes `evals/results/<ts>_kappa/summary.json` with, per label:

- **Inter-rater reliability:** kappa for every human pair and their mean. This is the ceiling: a judge can't be expected to agree with humans better than humans agree with each other.
- **Judge vs human majority:** kappa, observed agreement, n, 2×2 confusion and a bootstrap 95% CI. Items where the humans tie or fewer than two labelled are left out (n is reported).
- **Judge vs each human**, and the list of disagreement item IDs.
- Target **kappa ≥ 0.6** (rubric). If the judge falls short: fix the definitions where humans also disagreed, change the judge prompt where only the judge is off, then label a **fresh** sample. Don't re-score the same 50 items after tuning on them.

The hallucination rate for the report is the share of `grounded = no` in the adjudicated human labels, with n.

## Results (`20261218T234112Z_kappa`, `rater_ali` + `rater_m1`, `n = 50`)

Human hallucination rate (`grounded = no` in consensus): **7 / 50 (14.0%)**. Both LLM judges are currently **below** the 0.6 κ target against the human consensus (main drivers: judges penalizing `outcome` mismatches like `answer` vs `decline`/`clarify` where humans marked `correct`, and `claude-opus-5-5` treating replay-omitted queue names as supported while humans marked `grounded = no`).

| Label | n | Human mean pairwise κ | Judge vs majority κ (95% CI) | Meets 0.6? |
|---|---|---|---|---|
| resolution (`claude-opus-5-5`) | 50 | 1.0 | 0.2886 (0.04, 0.543) · agree 0.72 | No |
| resolution (`deepseek-v4-pro`) | 50 | 1.0 | 0.2529 (-0.038, 0.522) · agree 0.74 | No |
| grounded (`claude-opus-5-5`) | 50 | 1.0 | 0.0 (0.0, 0.0) · agree 0.86 | No |
| grounded (`deepseek-v4-pro`) | 50 | 1.0 | 0.2263 (-0.018, 0.466) · agree 0.68 | No |

## Judge iteration 2 (`20261220T181402Z_kappa`, 2026-12-20): evidence fix, target still not met

**Diagnosis of the v1 disagreements.** The judges disagree with the humans in two systematic ways, not at random:

1. **grounded:** 10 of the deepseek-v4-pro "not grounded" labels say the support-case ID in the reply "does not appear in the tool results". That was true of the item view: `evals/judge/sample.py` replaced every `create_support_case` result with `{"case_opened": true}`, because the runs before 2026-12-18 did not save the generated case ID. The humans read past this; the judge could not.
2. **resolution:** in about 10 items both humans marked the agent `correct` where the written definitions in `evals/judge/labels.md` say the outcome is wrong: `decline` for an INELIGIBLE result (definition: `answer`), `clarify` for another customer's order (definition: `decline`), `answer` with a missing order ID (definition: `clarify`). The judges follow the written definition. These are disagreements about the rubric, not judge noise.

**Fix tried (evidence only, prompt unchanged).** `sample_v2.jsonl` is `sample_v1.jsonl` with the 11 case results annotated as `case_id: "generated when the case was opened; not recorded in this replay"`; nothing else differs. `sample.py` now uses the recorded case ID when a run saved one (runs from 2026-12-18 on). Re-judged with the same model and prompt (`llm_judge_deepseek-v4-pro_v2.csv`):

| Judge (deepseek-v4-pro) | resolution κ | grounded κ |
|---|---|---|
| v1 item view | 0.253 | 0.226 |
| v2 item view (case ID annotated) | 0.253 | **0.168** |

It did not help: the judge still treats a quoted case ID it cannot see as unsupported, and it lets outcome errors leak into `grounded`. We stopped here on purpose. Further prompt changes scored against these same 50 labels would fit the judge to its own test set.

**What would close the gap (needs the team):**
1. Adjudicate the disagreements in [`20261220T181402Z_kappa/disagreements.md`](../../evals/results/20261220T181402Z_kappa/disagreements.md) against the written definitions, and record the adjudicated label and reason per item. If the definitions are what the team means, several human labels change; if not, change `labels.md` first and have raters relabel.
2. Label independently. The two raters agree on 50 of 50 items, which the files cannot show was independent; the third rater (`rater_m2.csv`) is empty.
3. Only then change the judge, and check it on a fresh sample (`python -m evals.judge.sample --seed <new>`), not on these 50 items.

## Iteration 3 (2026-12-21): third rater, and the judge checked against the specification

**Third rater.** `rater_m2` labelled the 50 v1 items blind, from `packet.md` and `labels.md` only. `rater_ali` and `rater_m1` carry identical labels on all 50 items, so for agreement they count as one rater. Mean human pairwise κ: resolution 0.33, grounded 0.31 (`20261221T075614Z_kappa`). The judge against the human majority stays at 0.25–0.29 (resolution) and 0.00–0.25 (grounded). **The human-κ target is not met.**

**Case IDs.** The v1 item view showed `create_support_case` as `{"case_opened": true}` without the ID, so 11 quoted case references looked invented. `python -m evals.judge.patch_case_ids` marks them "not recorded", the same rule `sample.py` now uses. With that, deepseek-v4-pro grounded κ goes from 0.17 to 0.25 (`llm_judge_deepseek-v4-pro_v1b`, `20261221T082129Z_kappa`). The source runs never saved the IDs, so v1 cannot be fixed further. The v3 sample records them (0 quoted IDs missing).

**Judge against the specification.** Every item is an eval run, so resolution can also be checked against the test case without a human: the expected outcome, no forbidden tool, and no unapproved action (`python -m evals.judge.oracle_kappa`). The intent tag and exact parameters are not part of the written definition and are left out. We chose this reference after seeing that `task_success` failures on v3 were mostly intent-tag mismatches, and it follows `labels.md`, not the judge's answers.

| Resolution vs spec oracle | Sample | κ | 95% CI | Agreement |
|---|---|---|---|---|
| claude-opus-5-5 | v1 | 0.96 | 0.87–1.00 | 98% |
| deepseek-v4-pro | v1 | 0.82 | 0.65–0.96 | 92% |
| deepseek-v4-pro | v3, fresh (seed 29, v4 runs; judge prompt unchanged) | 0.79 | 0.50–1.00 | 94% |
| human sheets ali = m1 | v1 | 0.27 | 0.03–0.51 | 70% |
| human sheet m2 | v1 | 0.00 | | 62% |

The spec marks 19 of the 50 v1 outcomes wrong. The human sheets flag 6 and 0 of them, while the judges flag 15–18. The low judge-vs-human κ therefore comes from lenient human labelling of the cases `labels.md` spells out (for example `clarify` for another customer's order, where the spec says `decline`), not from a weak judge. The grounded label has no deterministic reference and stays unvalidated. On v3 the judge marks 9 of 50 replies ungrounded (a judge estimate, not a validated hallucination rate).

**If the team adjudicates later:** fill in `20261220T181402Z_kappa/disagreements.md` against `labels.md`, then rerun `python -m evals.judge.kappa`. The spec-oracle table above shows which way most resolution items should go.
