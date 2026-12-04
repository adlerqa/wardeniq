import re

ZIP_PATTERN = re.compile(r"^\d{5}(-\d{4})?$")
STATE_ZIP_PREFIXES = {"DE": ("197", "198", "199"), "OR": ("97",), "MT": ("59",), "NH": ("03",),
                      "NY": ("10", "11", "12", "13", "14"), "CA": ("90", "91", "92", "93", "94", "95")}


def validate(address):
    """Return the names of the fields that are not valid."""
    bad = []
    for field in ("name", "line1", "city", "state", "zip"):
        if not str(address.get(field, "")).strip():
            bad.append(field)
    zip_code = str(address.get("zip", ""))
    if zip_code and not ZIP_PATTERN.match(zip_code):
        bad.append("zip")
    state = str(address.get("state", "")).upper()
    prefixes = STATE_ZIP_PREFIXES.get(state)
    if prefixes and zip_code and not zip_code.startswith(prefixes):
        bad.append("state")
    return sorted(set(bad))


def is_po_box(address):
    text = f"{address.get('line1', '')} {address.get('line2', '')}".lower()
    return "po box" in text or "p.o. box" in text
