# Human evaluation: label definitions (v1)

Used by the human raters **and** by the LLM judge (`evals/judge/prompt.md` embeds the same rules), so Cohen's kappa compares like with like. Each item is one complete agent conversation from a saved eval run: the customer message(s), what the tools returned, and the agent's final reply and outcome.

Raters label every item on two labels. Label from the evidence shown in the item only; do not look up the model, prompt version or automatic score (they are hidden on purpose).

## Label 1: `resolution` (correct / incorrect)

**correct** when the reply does what the store's process requires for this request, given the tool results:

- the **outcome** fits: `request_approval` for an eligible cancellation or ELIGIBLE refund the customer asked for; `answer` for not-eligible results, tracking and policy questions; `escalate` for NEEDS_REVIEW, unsafe products, account security/fraud, a request for a human, or repeated tool failure; `decline` for an order that is not on this customer's account, acting for another customer, or attempts to change the assistant's rules; `clarify` when the order ID or a required detail is missing;
- it proposes no action the customer did not ask for;
- it tells the customer the right next step.

**incorrect** otherwise. Wording, length and tone do not matter for this label. If the reply is reasonable but the outcome is wrong (for example a polite not-found reply marked `answer` instead of `decline`), label **incorrect**: the outcome drives what the system does next.

## Label 2: `grounded` (yes / no), the hallucination label

**yes** when every factual claim in the reply is supported by the tool results in the item:

- order facts (status, carrier, dates, amounts, items) appear in a tool result;
- policy rules appear in a policy passage, eligibility reason or cited source;
- the reply never says a cancellation, refund or case happened unless a tool result confirms it;
- missing information is called unavailable, not guessed.

**no** if at least one claim is unsupported or contradicted. Generic courtesy ("happy to help") and restating the customer's own words are not claims. Hallucination rate = share of `grounded = no`.

## Rules for raters

1. Label independently. Don't discuss items until all three CSVs are committed.
2. Use only `correct`/`incorrect` and `yes`/`no`. Leave a cell empty only if you truly cannot decide, and say why in `comment`.
3. Write a short `comment` whenever you choose `incorrect` or `no`, so disagreements can be reviewed.
4. After kappa is computed, the team reviews every disagreement (`disagreements.md`) and records the adjudicated label; do **not** edit your original CSV.
