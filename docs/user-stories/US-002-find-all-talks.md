# US-002: Find all public talks of a person with one command

Status: active
Area: sources
Source: user's draft in the chat, 2026-12-15 ("a tool to find all his youtube interviews, transcribe all of them")

**Story:** As the owner, I want one command to find a person's public
YouTube talks and turn them into text, so that I do not search and
transcribe by hand.

## Acceptance criteria

- [ ] `mindavatar source find <person>` lists the person's talks with a
  link, a date and a kind for each.
- [ ] Copies and short cuts of a longer talk are not counted twice. (added)
- [ ] `mindavatar source fetch <person>` gives each accepted talk a
  transcript with timestamps, from captions or from speech-to-text.
- [ ] A stopped run goes on where it stopped, and a small test run never
  writes over a full result. (added)
- [ ] The owner gets a summary by year and kind, and the list of doubtful
  videos. (added)

## History

- 2026-12-15 — created as draft from the user's draft — approved by user: no
- 2026-12-15 — set to active after the owner's yes ("Make all four active") — approved by user: yes
