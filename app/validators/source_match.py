"""Comparison of extracted identifiers with the source text (stage 8 design, V-9)."""

INVOICE_IDENTIFIER_DROP = "-. \n\t\r"  # case, whitespace, line breaks, dashes, dots
MESSAGE_REFERENCE_DROP = "- \n\t\r"  # case, spaces, dashes


def canonical(text: str, drop: str = INVOICE_IDENTIFIER_DROP) -> str:
    """Casefold and remove the given characters: ``"F-2026 .0042"`` -> ``"f20260042"``."""
    return text.casefold().translate({ord(char): None for char in drop})


def appears_in(value: str, sources: list[str | None], drop: str = INVOICE_IDENTIFIER_DROP) -> bool:
    """True when ``value`` is contained in any source after canonicalization.

    A value that canonicalizes to nothing (only dashes, for example) never
    counts as found: it cannot prove anything.
    """
    needle = canonical(value, drop)
    if not needle:
        return False
    return any(needle in canonical(source, drop) for source in sources if source)
