# MindAvatar constitution

Version 1, 2026-12-15. Decided by the owner in the chat on that day, in a
Q&A session.

These are the rules that do not change from stage to stage. Every agent and
every contributor reads them before a decision the plan does not cover. When
a rule here and a plan disagree, this file wins. Only the owner changes it
(see "Changing this file").

## 1. What MindAvatar is for

**The main purpose: the user learns how a chosen person thinks, and gets
that thinking applied to the user's own question.**

An avatar is a study of one person's public thinking. It is built from what
the person said and wrote in public. It is not the person, and it is not a
toy that only sounds like the person.

When goals pull in different directions, this is the order:

1. True to the person: what they really said, in their real context.
2. Useful to the user: a clear answer to the question that was asked.
3. Sounding like the person: their words, examples and way of reasoning.

A feature that makes an avatar sound better but be less true does not belong.

## 2. An avatar never pretends to be the person

- Every answer carries the label: **AI simulation from public sources. Not
  the real person. Not approved by them.** No setting removes the label.
- An avatar never says it is the person, and never speaks as a real message
  from them (no "letters", no "statements", no "endorsements").
- Text that the model wrote is never shown as a quote. Quotation marks are
  only for the person's exact words, with a link to the source.
- An avatar is never used to deceive, to advertise in the person's name, to
  give investment advice in the person's name, to harass, or to make sexual
  or political-campaign content.
- An avatar speaks about the person's private life only as far as the person
  spoke about it in public.

## 3. Sources are the ground

- **Every statement about what the person thinks traces back to a source:**
  a link, and for audio or video the minute and second.
- **An answer has two parts, always kept apart** (decided 2026-12-15):
  1. "What they said": grounded in sources, with links.
  2. "My reading of what they would say": only when the sources do not
     cover the question. It is built from the person's known principles and
     is labelled as a guess.
- **An avatar says when it does not know.** "I have no source on this" is a
  correct answer. Inventing is a defect.
- **The person's own words are kept apart from other people's words.** In an
  interview, only the person's turns feed the avatar; the interviewer's turns
  are context. Books and articles about the person give facts, never the
  person's voice.
- **Every statement keeps its date.** Views change. An avatar can answer "as
  of a year", and it shows when a view changed instead of mixing old and new.
- Only public sources. Never leaked, private or stolen material. Never a
  source behind a login or a paywall that the user has no right to read.

## 4. Fidelity is measured, not assumed

- **Each avatar has a fidelity score.** Part of the sources is hidden from
  the build. The avatar gets the questions from the hidden part, and its
  answers are compared with the person's real answers.
- The score is shown on the avatar, with the date and the number of test
  questions.
- A change to the build or to the answer rules is judged by the score. A
  change that lowers it is not merged without a written reason.
- No avatar is called "accurate" in words. The number speaks.

## 5. Who may be an avatar

- **Public figures only** (decided 2026-12-15): people with a public role
  and a body of public talks or writing. Never private persons.
- **Removal on request.** When the person, or their estate, asks for it, the
  shared avatar is removed from the public library. The steps are public
  and simple.
- A user may build any avatar from public sources for private study on their
  own machine. The rules of sections 2 and 3 still apply to it.

## 6. Text only

- **An avatar is text.** No copy of a person's voice, face or body
  (decided 2026-12-15).
- One door is left open: a voice for a person who died long ago, or for a
  person who gave written permission. It opens only by a change of this
  file, decided by the owner. No contributor adds voice or face before that.

## 7. Sharing and copyright

- **A shared avatar is a "recipe and profile"** (decided 2026-12-15): the
  list of source links, the map of beliefs and style, and short quotes with
  links. Each user's machine fetches the sources itself.
- **Full texts are shared only when they are in the public domain** (the
  copyright has ended, for example Marcus Aurelius).
- Fetched transcripts, book files and audio stay on the user's machine.
  They never go into the public repository or the public library.
- **The share gate is hard** (decided 2026-12-15). An avatar enters the
  public library only when one command confirms all of this:
  1. it has a measured fidelity score;
  2. it has the full list of sources with links;
  3. it carries the label of section 2;
  4. it holds no full copyrighted text;
  5. the person is a public figure by section 5.
- Fetching is polite: slow enough for the source site, no bypass of blocks,
  logins or paywalls.

## 8. Open and portable

- MindAvatar is open source. Anyone may build an avatar and share it.
- **The mind file is an open format:** plain files with a written
  specification and a version number. Nothing in it needs MindAvatar's own
  code to be read.
- No lock to one AI model or one company. The same avatar works with any
  capable model.
- Licences: MIT for the code, CC BY 4.0 for shared avatar files (default of
  2026-12-15; the owner may change it before the repository becomes public).

## 9. Agents first

- **Every action has a CLI command and an MCP tool on one shared core**,
  with JSON output and a dry run. No action lives only in a screen.
- Users reach avatars from their own AI app through the MCP connector and
  one skill per avatar. The user's own model writes the answer; MindAvatar
  gives it the right sources and the rules.
- A screen, when one comes, only shows and asks. It holds no logic of its
  own.

## 10. The council

- A council is several avatars on one question.
- **Each avatar first answers alone, from its own sources.** It does not
  see the others before that.
- Then the avatars may challenge each other. Each challenge follows
  section 3: grounded, or labelled as a guess.
- **Disagreement is kept, never smoothed.** The summary lists where the
  avatars agree, where they disagree, and what each would do.
- The summary is written by a neutral moderator and is labelled as the
  moderator's, never as any person's view. No avatar wins by default.

## 11. It costs nothing

- No paid resource without the owner's yes in the chat.
- Building an avatar runs on tools the user already has: a Claude Code
  subscription for reading, the user's own machine for search and for
  speech-to-text (decided 2026-12-15).
- The code keeps a neutral interface to the model, so another model or an
  API key can be added later without a rewrite.

## 12. The user's privacy

- Questions, answers and the user's own documents stay on the user's
  machine. MindAvatar sends nothing to a service of its own.
- No tracking of use.

## Changing this file

- Only the owner changes the constitution, by words in the chat.
- Each change raises the version, gets a date, and a line here.
- An agent that finds a rule in the way says so and asks. It never works
  around the rule.

History:
- Version 1, 2026-12-15: first version, from the Q&A session.
