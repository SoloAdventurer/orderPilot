"""`search_policy`: wrapper around the policy index with a relevance floor."""

from __future__ import annotations

import logging

from app.config import get_settings
from app.observability.telemetry import guard_blocks_total
from app.retrieval.policies import MIN_SCORE, get_index
from app.security.guards import screen_passage
from app.tools.errors import ToolFailure
from app.tools.schemas import ErrorCode, PolicyPassage, PolicySearchResult, SearchPolicyInput, ToolContext

log = logging.getLogger(__name__)


def search_policy(ctx: ToolContext, inp: SearchPolicyInput) -> PolicySearchResult:
    hits = get_index().search(inp.query, k=inp.k, policy_type=inp.policy_type.value if inp.policy_type else None)
    hits = [(c, s) for c, s in hits if s >= MIN_SCORE]
    if get_settings().guards_enabled:
        # Indirect injection: passage text that addresses the model or tries to change its rules is
        # never real policy, so the model doesn't see it.
        kept = []
        for c, s in hits:
            if flags := screen_passage(c.text):
                log.warning("dropped policy passage %s: %s", c.source_id, flags)
                guard_blocks_total.add(1, {"guard": "policy_passage"})
            else:
                kept.append((c, s))
        hits = kept
    if not hits:
        # Weak retrieval: the agent must clarify or escalate instead of inventing a policy.
        raise ToolFailure(ErrorCode.POLICY_NOT_FOUND, "No policy section matches this question closely enough.")
    return PolicySearchResult(passages=[
        PolicyPassage(source_id=c.source_id, policy_type=c.policy_type, version=c.version, section=c.section,
                      text=c.text, score=round(s, 4), trusted=True)
        for c, s in hits
    ])
