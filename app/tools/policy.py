"""`search_policy`: wrapper around the policy index with a relevance floor."""

from __future__ import annotations

from app.retrieval.policies import MIN_SCORE, get_index
from app.tools.errors import ToolFailure
from app.tools.schemas import ErrorCode, PolicyPassage, PolicySearchResult, SearchPolicyInput, ToolContext


def search_policy(ctx: ToolContext, inp: SearchPolicyInput) -> PolicySearchResult:
    hits = get_index().search(inp.query, k=inp.k, policy_type=inp.policy_type.value if inp.policy_type else None)
    hits = [(c, s) for c, s in hits if s >= MIN_SCORE]
    if not hits:
        # Weak retrieval: the agent must clarify or escalate instead of inventing a policy.
        raise ToolFailure(ErrorCode.POLICY_NOT_FOUND, "No policy section matches this question closely enough.")
    return PolicySearchResult(passages=[
        PolicyPassage(source_id=c.source_id, policy_type=c.policy_type, version=c.version, section=c.section,
                      text=c.text, score=round(s, 4), trusted=True)
        for c, s in hits
    ])
