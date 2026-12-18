"""Subject normalization for grouping messages into threads.

A thread, for the Threads pane, is the set of messages whose subjects are equal
once the decorations that mail clients and list servers add are removed:

- reply and forward prefixes, in English and in the localized forms common
  clients emit (``Re:``, ``Fwd:``, ``FW:``, ``AW:``, ``WG:``, ``SV:``, ``VS:``,
  ``Antw:``, ``TR:``, ``RIF:``, ``Réf:``, ``Enc:``, ``Odp:``), including counted
  forms such as ``Re[2]:``, ``Re(2):`` and ``Re^2:``, and full-width colons;
- bracketed tags such as a list server's ``[Web-bot-auth]``, wherever they occur
  among the leading prefixes (a cross-posted reply can carry several);
- a trailing ``(fwd)`` marker.

Stripping repeats until nothing more is removed, so ``[List] Re: [Other] Fwd:
Topic`` reduces to ``Topic``. Whitespace runs collapse to one space.

:func:`thread_key` is the grouping key stored in ``messages.thread_key``: the
normalized subject, case-folded. :data:`THREAD_KEY_VERSION` names the rule;
the store recomputes every stored key when the running value differs from the
one it last applied (see ``Store.sync_thread_keys``).
"""

from __future__ import annotations

import re

#: Generation of the normalization rule. Increase it whenever
#: :func:`normalize_subject` changes what it returns for any input, so stored
#: keys are recomputed on the next open.
THREAD_KEY_VERSION = 1

_PREFIX_WORDS = r"re|fwd?|aw|wg|sv|vs|antw|tr|rif|r[ée]f|enc|odp"

_LEADING = re.compile(
    r"^\s*(?:"
    rf"(?:{_PREFIX_WORDS})\s*(?:\[\d+\]|\(\d+\)|\^\d+)?\s*[:：]"
    r"|\[[^\]]*\]"
    r")\s*",
    re.IGNORECASE,
)
_TRAILING_FWD = re.compile(r"\s*\(fwd\)\s*$", re.IGNORECASE)
_SPACES = re.compile(r"\s+")


def normalize_subject(subject: str | None) -> str:
    """Return ``subject`` without reply/forward prefixes and list tags.

    The original case is kept; ``None`` and an all-decoration subject return
    the empty string.
    """
    if not subject:
        return ""
    text = _SPACES.sub(" ", subject).strip()
    while True:
        stripped = _TRAILING_FWD.sub("", _LEADING.sub("", text, count=1))
        if stripped == text:
            return text
        text = stripped


def thread_key(subject: str | None) -> str:
    """Return the thread grouping key for ``subject`` (``""`` when it has none)."""
    return normalize_subject(subject).casefold()
