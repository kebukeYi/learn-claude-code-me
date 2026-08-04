import re


def slugify(text: str) -> str:
    """Convert input text into a URL-friendly slug.

    - Lowercases the text
    - Converts non-alphanumeric characters (spaces, punctuation) to hyphens
    - Collapses consecutive hyphens into a single hyphen
    - Strips leading/trailing hyphens

    Example:
        >>> slugify("Hello, World!")
        'hello-world'
    """
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-+", "-", text)
    return text.strip("-")
