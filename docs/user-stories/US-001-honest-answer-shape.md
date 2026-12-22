# US-001: Every answer is labelled and shows what is sourced

Status: active
Area: answers
Source: the owner's answers in the Q&A in the chat, 2026-12-15 ("Sources plus labelled guess")

**Story:** As a user, I want every answer of an avatar to show what the
person really said apart from what is a guess, so that I am never misled
about a real person's words.

## Acceptance criteria

- [ ] Every answer carries the label "AI simulation from public sources.
  Not the real person. Not approved by them." (added)
  Test: tests/test_answer.py::test_label_first_and_last_line
- [ ] The "what they said" part lists its sources with links; the "my
  reading" part is marked as a guess and is left out when it is not needed.
  Test: tests/test_answer.py::test_reading_is_outside_said_section
- [ ] Quotation marks hold only the person's exact words, with a link.
  (added)
  Test: tests/test_answer.py::test_changed_quote_fails
- [ ] No setting and no way of calling the tool (CLI, MCP) drops the label.
  (added)
  Test: tests/test_answer.py::test_model_copy_cannot_change_rendered_label

## History

- 2026-12-15 — created as draft from the owner's Q&A answers — approved by user: no
- 2026-12-15 — set to active after the owner's yes ("Make all four active") — approved by user: yes
- 2026-12-15 — test names added after PR #6; the wording of the story did not change — approved by user: not needed
