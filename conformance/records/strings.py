def safe_segment(text: str) -> bool:
    return len(text) > 0 and text.isascii() and text.isprintable()


def check_tag(text: str) -> int:
    if text.isascii() and text.isalnum():
        return 0
    return -1
