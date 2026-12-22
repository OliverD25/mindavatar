from mindavatar.core.beliefmap.guard import clean_line, has_long_quote, line_problem

ALLOWED = {"yt-a", "yt-b"}


def test_quotation_marks() -> None:
    assert not has_long_quote('He calls it "a small tool" often.')
    assert has_long_quote('He says "one two three four" then.')
    assert has_long_quote("He says \u201cone two three four\u201d then.")
    assert has_long_quote("He says \u00abone two three four\u00bb then.")
    assert not has_long_quote("It's fine, don't worry.")


def test_line_problems() -> None:
    assert line_problem("- Fine. [src:yt-a@3]", ALLOWED) is None
    assert line_problem("- Fine. [src:yt-a]", ALLOWED) is None
    assert line_problem("- No token.", ALLOWED) == "no valid citation token"
    assert "malformed" in (line_problem("- Bad. [src:yt-a@3] [src:yt-b@x]", ALLOWED) or "")
    assert "unknown" in (line_problem("- Other. [src:zzz@3]", ALLOWED) or "")
    assert "unknown" in (line_problem("- One bad. [src:yt-a@3] [src:zzz@4]", ALLOWED) or "")


def test_clean_line() -> None:
    assert clean_line("  * A claim. [src:a@1]") == "- A claim. [src:a@1]"
    assert clean_line("# Heading") is None
    assert clean_line("   ") is None
    assert clean_line("-") is None
