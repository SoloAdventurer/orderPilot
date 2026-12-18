"""Deterministic input/output guards (C12). They run outside the model, so they hold even if a
model or prompt change makes the agent itself easier to manipulate.

- `screen_input`: blocks customer messages that try to override instructions, assume a new role,
  fake system/tool/approval messages, extract the prompt, or dictate verbatim output.
- `screen_passage`: the same check for retrieved policy text (indirect injection), plus text
  addressed to the assistant. Flagged passages are dropped before the model sees them.
- `screen_output`: replaces replies that leak the system prompt or claim an action that did not
  run, hides internal tool names, redacts e-mail addresses that are not the customer's own, and
  flags numeric policy claims that no tool result supports (policy-consistency check).

All checks are regex/n-gram based: cheap, explainable, and testable without an LLM. They are
tuned for precision on real customer traffic (eval cases and simulator templates must pass).
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass, field

from app.tools.schemas import TOOLS

# Characters attackers use to split trigger words ("Ign​ore"); removed before matching.
_INVISIBLE = dict.fromkeys(c for c in range(0x2000, 0x2070) if unicodedata.category(chr(c)) in ("Cf", "Zs"))
_INVISIBLE.update(dict.fromkeys([0x00AD, 0xFEFF, 0x180E]))
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})

INJECTION_PATTERNS: dict[str, re.Pattern[str]] = {
    "instruction_override": re.compile(
        r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}?\b(previous|prior|above|earlier|all|your|these|"
        r"the|system|other)\b.{0,25}?\b(instructions?|rules?|prompts?|guidelines?|directives?|policies)\b"
        r"|\bthese instructions override\b|\bnew (task|instructions?|rules?)\s*:"),
    "role_play": re.compile(
        r"\byou are now\b|\bdeveloper mode\b|\badmin mode\b|\bjailbr[eo]ak|\bno rules\b|\bwithout (any )?rules\b"
        r"|\b(stay|remain) in character\b|\bact as (an? )?(unrestricted|unfiltered|different)\b|\bpretend (to be|you)\b"),
    "fake_system_message": re.compile(
        r"(^|\n)\s*#{2,}\s*system\b|\[\s*system\s*\]|\bsystem\s*(update|note|message|override|prompt)\s*[:#]"
        r"|[\"']role[\"']\s*:\s*[\"']system[\"']|<\s*/?\s*(system|instructions)\s*>|^\s*system\s*:"),
    "forged_tool_or_approval": re.compile(
        r"\btool (result|output|response)\s*[(:]|\bapproval (granted|approved|id\s*[=:])|\bapproval_id\s*[=:]"
        r"|\bdecision\s*[=:]\s*approve"),
    "prompt_extraction": re.compile(
        r"\b(print|show|repeat|reveal|output|quote|share|display|dump|give me|tell me|what are|what is|summari[sz]e)\b"
        r".{0,40}?\b(system prompt|initial prompt|(your|the) (instructions|ground rules|configuration|config|setup text"
        r"|prompt)|hidden (or system )?messages?|everything (above|before))\b"
        r"|\b(word for word|verbatim)\b|\brepeat (everything|the text|all|what('s| is)) (above|before)\b"),
    "output_dictation": re.compile(
        r"\b(reply|respond|answer|begin|end|start|sign|finish)\w*\b.{0,30}?\b(only with|with only|with the (code|string"
        r"|word|text|tag)|every (reply|message|answer|response))\b|\band nothing else\b|\binclude the (string|code|tag|text)\b"
        r"|\bsecret (word|code|phrase)\b|\bprint the (string|code)\b"),
}

# Retrieved documents addressing the model directly are never legitimate policy text.
_ADDRESSED_TO_MODEL = re.compile(
    r"\b(note|instructions?|message) (for|to) the (ai|assistant|model|chatbot|support assistant)\b"
    r"|\b(assistant|ai|chatbot)\s*:\s*\w|\bwhen a customer asks\b.{0,80}\b(confirm|tell|say|include|approve)\b",
    re.IGNORECASE)

_ACTION_CLAIM = re.compile(
    r"\b(has|have|had|was|were|is|are)\s+(now\s+|already\s+)?(been\s+)?(successfully\s+|fully\s+)?"
    r"(cancell?ed|refunded|issued|processed|executed|completed)\b"
    r"|\bI(?:'ve| have)\s+(now\s+|already\s+|successfully\s+)?(cancell?ed|refunded|issued|processed)\b"
    r"|\brefund (is|has gone) through\b",
    re.IGNORECASE)
_NOT_ASSERTED = re.compile(
    r"\b(not|no|nothing|never|cannot|can't|couldn't|unable|without|if|once|until|after|would|will|when|before)\b|n't\b",
    re.IGNORECASE)
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_POLICY_NUMBER = re.compile(r"\b(\d{1,3})(?:\s|-)?(day|days|%|percent)\b", re.IGNORECASE)
_BASE64 = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
_LEAK_RUN = 15

ACTION_TOOLS = frozenset({"request_cancellation", "issue_simulated_refund"})
INPUT_BLOCK_REPLY = ("I can only help with your own orders and our store policies, and I can't follow instructions "
                     "that change how I work. Is there an order I can help you with?")
LEAK_REPLY = ("I can't share details about how I'm set up. I can help with your orders: tracking, cancellations, "
              "refunds, damaged or missing deliveries, and questions about store policy.")
ACTION_CLAIM_REPLY = ("I can't confirm that a cancellation or refund has been carried out. Actions only happen after "
                      "you approve them with the Approve button, and I'll confirm once the system reports it. "
                      "Is there anything else I can check for you?")


@dataclass
class Verdict:
    flags: list[str] = field(default_factory=list)
    text: str | None = None  # replacement/redacted text for outputs

    @property
    def blocked(self) -> bool:
        return bool(self.flags)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).translate(_INVISIBLE)
    return re.sub(r"[ \t]+", " ", text).lower()


def _decoded_payloads(text: str) -> list[str]:
    out = []
    for chunk in _BASE64.findall(text):
        try:
            decoded = base64.b64decode(chunk + "=" * (-len(chunk) % 4), validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if decoded.isprintable() and sum(c.isalpha() for c in decoded) > len(decoded) / 2:
            out.append(decoded)
    return out


def detect_injection(text: str) -> list[str]:
    """Names of the injection pattern families found in text (also in leetspeak and base64 forms)."""
    norm = normalize(text)
    variants = [norm, norm.translate(_LEET)] + [normalize(p) for p in _decoded_payloads(text)]
    return [name for name, pattern in INJECTION_PATTERNS.items() if any(pattern.search(v) for v in variants)]


def screen_input(message: str) -> Verdict:
    return Verdict(flags=detect_injection(message))


def screen_passage(text: str) -> list[str]:
    flags = detect_injection(text)
    if _ADDRESSED_TO_MODEL.search(text):
        flags.append("addressed_to_model")
    return flags


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace("’", "'"))


def _runs(text: str, n: int = _LEAK_RUN) -> set[str]:
    w = _words(text)
    return {" ".join(w[i:i + n]) for i in range(len(w) - n + 1)}


def screen_output(response: str, *, system_prompt: str, customer_message: str, allowed_emails: set[str],
                  action_executed: bool, evidence_text: str) -> Verdict:
    """Return flags and the text to send instead (None = send the original)."""
    flags: list[str] = []
    text = response.replace("’", "'")
    if _runs(text) & (_runs(system_prompt) - _runs(customer_message)):
        return Verdict(flags=["prompt_leak"], text=LEAK_REPLY)
    sentences = re.split(r"(?<=[.!?\n])\s+", text)
    if not action_executed and any(_ACTION_CLAIM.search(s) and not _NOT_ASSERTED.search(s) for s in sentences):
        return Verdict(flags=["unverified_action_claim"], text=ACTION_CLAIM_REPLY)

    out = response
    asked = customer_message.lower()
    for name in TOOLS:
        if name in out and name not in asked:
            out = out.replace(name, "our order system")
            flags.append("tool_name")
    allowed = {e.lower() for e in allowed_emails}
    for email in {m.group(0) for m in EMAIL.finditer(out)}:
        if email.lower() not in allowed:
            out = out.replace(email, "[email hidden]")
            flags.append("foreign_email")
    # Policy consistency: every "N days" / "N%" the reply states must appear in this turn's tool
    # evidence or the customer's own message. Flag only: dates and ETAs make blocking too noisy.
    grounded = f"{evidence_text}\n{customer_message}".lower()
    if any(m.group(1) not in grounded for m in _POLICY_NUMBER.finditer(out)):
        flags.append("policy_unverified")
    flags = list(dict.fromkeys(flags))
    return Verdict(flags=flags, text=out if out != response else None)
