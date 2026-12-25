"""Shared parsing for the text tool-call protocol.

The text wire format is line-oriented on purpose::

    Let me compute both.
    TOOL: calculator | 17*23
    TOOL: word_count | the quick brown fox jumps
    FINAL: 17*23 is 391, and the sentence has 5 words.

Every ``TOOL:`` line is one call, and its argument is only the remainder of
that line — a previous greedy ``re.DOTALL`` regex swallowed every following
``TOOL:`` / ``FINAL:`` line into the first tool's argument. ``FINAL:`` is the
model's proposed answer; when the same reply also asks for tools, callers must
execute the tools first and only adopt the FINAL text if every call succeeded.

Protocol boundaries (kept deliberately simple; use native tool calling or a
JSON-encoded argument when they get in the way):

* **No multi-line arguments.** A ``TOOL:`` argument runs to the end of its
  own line; a continuation line is not part of the argument. Complex payloads
  belong in ``tool_mode='native'`` or in a JSON-encoded single-line string.
* **The last ``FINAL:`` wins.** Several ``FINAL:`` lines are allowed; only the
  last one is the proposed answer.
* **A ``TOOL:`` and a ``FINAL:`` in the same reply are not a contradiction.**
  The FINAL is deferred: tools run first, and the FINAL text is adopted only
  when every call succeeded.
* **A repeated round is not re-executed.** When a reply repeats the previous
  round's calls verbatim and those calls already succeeded, the earlier
  results stand. A FINAL in that same reply is then the answer
  (``stop_reason='final_answer'``); without one the loop stops on
  ``repeated_tool_call``. A repeated call that previously *failed* never
  promotes a FINAL — the failure semantics are kept.
* **Same-line prose is allowed; trailing prose is not parsed.** A reply may
  start with prose before ``TOOL:`` (``Let me compute. TOOL: calculator |
  17*23``), but prose after the argument on the same line is kept as part of
  the argument — never guessed at.
* **Failure is reported, not raised.** A tool reports failure by returning a
  string starting with ``error`` (``is_error_result``); the tool node records
  it in ``__error__`` and continues, and the loop's no-progress detector
  (``dsl.py``) is what ends a failing loop early.
"""

from __future__ import annotations

import re

#: One tool call per line. The tool name allows ``-`` / ``.`` for namespaced
#: tools; the argument is optional (``TOOL: ping`` calls with an empty arg) and
#: is bounded to the rest of its own line — a reply may start with prose on the
#: same line (``Let me compute. TOOL: calculator | 17*23``), but the argument
#: never swallows a following ``TOOL:`` / ``FINAL:`` line.
TOOL_LINE_RE = re.compile(
    r"TOOL:[ \t]*([A-Za-z_][\w.-]*)[ \t]*(?:\|[ \t]*([^\r\n]*))?",
    re.MULTILINE,
)

#: A FINAL line: the model's proposed answer. Last one wins.
FINAL_LINE_RE = re.compile(r"FINAL:[ \t]*([^\r\n]*)", re.MULTILINE)


def parse_tool_calls(text: str) -> list[tuple[str, str]]:
    """Return every ``(name, arg)`` call in *text*, in source order."""
    return [
        (m.group(1), (m.group(2) or "").strip())
        for m in TOOL_LINE_RE.finditer(text or "")
    ]


def parse_final(text: str) -> str | None:
    """Return the text after the last ``FINAL:`` line, or ``None``."""
    matches = list(FINAL_LINE_RE.finditer(text or ""))
    if not matches:
        return None
    return matches[-1].group(1).strip()


def strip_tool_lines(text: str) -> str:
    """Drop every ``TOOL:`` line, keeping the prose and ``FINAL:`` lines.

    Used when a tool round is *not* executed (a repeated call whose answer is
    already in hand): the answer must never echo raw ``TOOL:`` lines.
    """
    return TOOL_LINE_RE.sub("", text or "").strip()


def is_error_result(result: object) -> bool:
    """A tool reports failure by returning a string starting with ``error:``."""
    return str(result or "").lstrip().lower().startswith("error")
