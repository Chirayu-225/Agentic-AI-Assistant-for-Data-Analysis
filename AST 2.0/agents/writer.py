"""
writer.py - lets the AI put computed facts into sentences, without ever giving it a figure or taking one from it.

    summary(facts, what)          1 AI call. Up to 5 sentences with the figures put in by code; [] when none can be used
    accepted(sentence, facts)     the finished sentence, or None

A fact is a key and its slots, each with the words that code made: {"f1": {"name": "Net revenue", "change": "fell by 27.5% against the week
before"}}. The AI gets the names of the facts and of the slots, and writes "{f1.name} {f1.change}." Everything else in a sentence must be one
of WORDS, a short list without any direction, size, number, cause, comparison or "not". So a sentence cannot say anything that code did
not compute, whatever a metric is called and whatever the model was told in its name. A sentence that breaks a rule is dropped, never
repaired. The caller sets the privacy rules, and writes down that a call is made (jobs/brief_job.py).
"""
from __future__ import annotations

import re

from llm import gate, llm_provider
from security.prompt_injection_guard import wrap_untrusted

MOST, LONGEST = 5, 300
WORDS = frozenset("""a also an and are at came figure figures for had has here in is it its look now of on our stands stood team that the their this to value values
was watched we week were with""".split())
_SLOT = re.compile(r"\{([a-z]+\d*)\.([a-z]+)\}")
_PLAIN = re.compile(r"[A-Za-z ,.;:]*")
_MEANS = {"name": "the name of the figure", "now": "its value, with the period", "before": "its value in the period before, with the words for that",
          "change": "how it moved against the period before, as a verb with its amount", "target": "how far it is from its target, such as: an amount above or below the target",
          "where": "in which group the largest part of the change is", "expected": "what is expected for the next period, with a range", "count": "how many alerts were open"}


def accepted(sentence: str, facts: dict[str, dict[str, str]]) -> str | None:
    sentence = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", sentence).strip()
    used = _SLOT.findall(sentence)
    rest = _SLOT.sub(" ", sentence)
    if not used or len(sentence) > LONGEST or not _PLAIN.fullmatch(rest) or re.search(r"[.;:,][A-Za-z]", rest):
        return None
    if len({key for key, _ in used}) != 1 or any(slot not in facts.get(key, {}) for key, slot in used):
        return None                                         # a slot that is not there, or two facts in one sentence
    slots = [slot for _, slot in used]
    if len(set(slots)) != len(slots) or set(slots) == {"name"} or ("name" in facts[used[0][0]] and slots[0] != "name"):
        return None                                         # says nothing, or does not say first what it is about
    if any(word not in WORDS for word in re.findall(r"[A-Za-z]+", rest.lower())):
        return None
    out = " ".join(_SLOT.sub(lambda m: facts[m[1]][m[2]], sentence).split())
    out = re.sub(r"\s+([,.;:])", r"\1", out).rstrip(" ,;:")
    return out[:1].upper() + out[1:] + ("" if out.endswith(".") else ".")


def _prompt(facts: dict[str, dict[str, str]], what: str) -> str:
    lines = [f"{key}: slots {', '.join('{' + key + '.' + slot + '}' for slot in slots)}" + (f". Its name is: {slots['name']}" if "name" in slots else "") for key, slots in facts.items()]
    used = {slot for slots in facts.values() for slot in slots}
    return f"""You write a short summary of {what}. The figures are computed already. You do not see them, and you never write one: you write SLOTS, and the
app puts the figures in.

The facts, the most important first:
{wrap_untrusted(chr(10).join(lines), source_label="names of facts")}

What each slot says:
{chr(10).join(f"- {slot}: {_MEANS[slot]}" for slot in _MEANS if slot in used)}

Rules. A sentence that breaks one is thrown away:
- Write 2 to {MOST} sentences, one on each line, and nothing else.
- Each sentence is about ONE fact: all its slots begin with the same key. A slot is used once in a sentence.
- Begin with the name slot where the fact has one, such as: {{f1.name}} {{f1.change}}, and it {{f1.target}}.
- Besides slots, use ONLY these words: {' '.join(sorted(WORDS))}.
- No number, no direction, no size, no reason, no advice: the slots say all of that."""


def summary(facts: dict[str, dict[str, str]], what: str) -> list[str]:
    """`what`: words of the app, such as "one week"."""
    if not facts:
        return []
    raw = llm_provider.llm_chat_call(gate.says(_prompt(facts, what), gate.METRICS, gate.RESULTS), temperature=0.2, max_tokens=1500)
    out: list[str] = []
    for line in (raw or "")[:20_000].splitlines():
        said = accepted(line, facts)
        if said and said not in out:
            out.append(said)
    return out[:MOST]
