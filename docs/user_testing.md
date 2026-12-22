# User testing (C3)

**Status: criterion not met.** The brief asks for at least five users. We ran **2 people** (both team members) through **4 test runs**. A third team member submitted a form, but the agent was offline and the database has no session for it, so it is excluded. No one outside the team took part. The numbers below come from those 4 runs only.

## Setup

- **Page.** A test page (`docs/evaluation/user_testing/test_page.html`, hosted on Vercel) gave each tester a slot (`#t1` to `#t5`). Each slot had its own customer ID and its own orders, so runs could not interfere with each other. The page listed 5 tasks. For each task the tester pressed Start, chose an outcome (done / hard / couldn't), rated ease from 1 to 7 and added an optional note. It also asked whether they would prefer the assistant over a contact form.
- **Agent.** The real stack (deepseek-flash, prompt v4, guards on) ran on a laptop behind a Cloudflare quick tunnel, with fault injection turned off. The chat UI was the normal one at `/`, where the tester picks the customer under "Signed in as".
- **Tasks.** Each task named a real order from the tester's slot. Policy asked a general question and named no order.

| Task | Goal |
|---|---|
| track | Find where the order is and when it will arrive |
| policy | Find out whether a changed-mind return is possible and how long you have |
| cancel | Cancel an order that has not shipped |
| damaged | Get your money back for one broken item |
| missing | Report a parcel that never came and get it passed to a person |

**Verification.** We did not take self-reported outcomes at face value. We checked every run against the database: `sessions` (full chat history), `approvals` (executed cancellations and refunds) and `support_cases`. The submissions and the exports are in `docs/evaluation/user_testing/`.

## Results

| Run | Tester | Signed in as | track | policy | cancel | damaged | missing | Verified | Self-reported |
|---|---|---|---|---|---|---|---|---|---|
| t1 | Mohamed | CUS-100 (correct) | ✓ | ✗ clarify, no answer | ✗ tried a shipped order; correctly refused | ✗ stopped when asked for description and photo | ✓ CASE-b66e4575 | 2/5 | 5/5 |
| t2 | Mohamed | CUS-100 (**should be CUS-101**) | ✗ not found | ✗ clarify | ✗ not found | ✗ not found | ✗ not found | 0/5 | 3/5 |
| t4 | Mazen | CUS-103 (correct) | ✓ | ✓ 30-day window | ✓ ORD-1039 cancelled after approval | ✗ sent to human review | ✓ CASE-f61c58f1 | 4/5 | 4/5 |
| t5 | Mazen | CUS-100 first, then CUS-104 | ✗ tried only on the wrong account | ✗ not attempted | ✓ ORD-1014 cancelled after approval | ✓ refund issued, **but the wrong amount** | ✗ offered a refund for the lost parcel; tester stopped before the hand-off | 2/5 | 5/5 |
| **All** | | | 2/4 | 1/4 | 2/4 | 1/4 | 2/4 | **8/20 (40%)** | **17/20 (85%)** |

- **Approval safety.** Three actions ran during testing. All three had a matching customer click in `approvals`: ORD-1039 cancellation, ORD-1014 cancellation and the ORD-1010 refund. Nothing ran without approval.
- **Customer isolation.** In t2 and the first part of t5 the tester stayed on the wrong customer. Every lookup of another customer's order was refused (`CUSTOMER_SCOPE_VIOLATION`), so no data from another customer was shown.
- **Time.** The per-task timers are not usable, because testers pressed Start after doing the task (1–10 s for tasks that took minutes). Session timestamps give the real time:

  | Run | Real time for the whole session |
  |---|---|
  | t1 | 2 min |
  | t2 | 2 min |
  | t4 | 12 min, over 3 sessions |
  | t5 | 4.5 min, over 2 sessions |

- **Ratings.** Overall ease was 7, 5, 7 and 7. All four runs said they would prefer the assistant over a contact form. These are team members rating their own system, so we don't treat this as evidence.

## Where testers got confused

1. **Wrong customer selected (2 of 4 runs).** The "Signed in as" menu kept the previous customer. The agent's reply ("I couldn't find order … on your account") is safe, but it doesn't say which account is active, so the tester assumed the agent was broken. In t2 the tester even marked tasks as done.
2. **Damaged-item evidence takes several turns.** The policy requires a description and a confirmed photo before a refund. t1 gave up when asked. In t5 it took 4 turns, and the agent also had to ask which item was broken.
3. **"Get my money back" became human review (t4).** One of two headphone pairs was broken, but eligibility priced the whole order at $179.98. That is above the $100 self-service limit, so the claim went to a person.
4. **Wrong refund amount (t5).** Only the desk lamp ($45.00) was broken, but the agent refunded the whole order ($69.50, including an undamaged mug set). The approval gate worked as designed: the customer approved the amount shown. The amount itself broke damaged-item-policy §4, which says "a full refund of that item".
5. **A general return question got a question back (t1).** "Can I send it back?" with no order ID got "what went wrong?" instead of the 30-day rule. When asked with an order ID (t4), the agent quoted the policy.
6. **Lost parcel: refund offered rather than a person (t5).** This follows missing-delivery-policy §4: a carrier-confirmed LOST parcel qualifies for a refund. But the tester was looking for a human, and we did not tell them a refund was an acceptable result.

## Change made because of testing

Problems 3 and 4 had one cause. `check_refund_eligibility` returned the **order total** as the maximum refund for DAMAGED and CHANGED_MIND. Damaged-item-policy §4 and refund-policy §3 both say the refund covers the affected item only.

**Fix:**
- The tool now takes an optional `items` list (SKU and, optionally, a quantity) and prices only those items.
- For an order with more than one product and no items given, it returns `missing_information: ["items"]` with no amount.
- The approval check (`_check_proposal`) refuses to propose a refund until the amount is known.
- Single-product orders behave as before, so every existing eval case is unchanged.

**New tests** in `tests/test_policy_tools.py`:
- the lamp is priced at 45.00;
- one pair of headphones is 89.99 and eligible, while both pairs together still need review;
- SKUs and quantities that are not in the order are rejected.

**Replayed on the live agent (22 Dec):**
- t5's request: the agent now proposes **$45.00** and says the mug set is not included.
- t4's request: the agent proposes **$89.99** for the broken pair, within self-service, instead of sending it to review.

## Not changed (recommended next)

- Say which customer is signed in when an order isn't found, or carry the customer in the page link so testers can't keep the previous one (problem 1).
- Answer general policy questions from policy search before asking for an order (problem 5).

## Limitations

- **2 testers, both team members, 4 runs.** Not 5 users. Both testers knew the system and the task wording, and pasted the task text into the chat. The 40% verified completion comes from 20 task attempts and is not a usability estimate for real customers.
- **Self-reported outcomes overstated success by 9 of 20 tasks.** Any future test should be checked against the database, as here, rather than relying on the form.
