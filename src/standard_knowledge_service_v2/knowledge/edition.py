"""Only a dated standard identifier, not a serial or chapter, implies an edition."""
import re
import unicodedata


def edition_year(identifier):
    text = unicodedata.normalize("NFKC", str(identifier or "")).strip()
    match = re.search(r"\d\s*[-—–‑－:]\s*((?:19|20)\d{2})$", text)
    return match[1] if match else ""


def clean_version(value, chapter):
    version = str(value or "").strip()
    if not version or version.lower() in ("none", "null"):
        return ""
    compact = lambda v: re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v)))
    if compact(version) == compact(chapter) and re.fullmatch(r"\d+(?:\.\d+)+", compact(version)):
        return ""
    return version
