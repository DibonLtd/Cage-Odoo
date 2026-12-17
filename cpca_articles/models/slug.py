import re
import unicodedata


def slugify(text):
    """Return a URL slug: ASCII, lowercase, dash separated, at most 80 characters. May be empty."""
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:80].strip("-")
