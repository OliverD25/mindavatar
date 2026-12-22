# Rebuild test on a second machine, 2026-12-22

Roadmap stage 7, the point "A second machine installs the Jensen Huang recipe and rebuilds
a working avatar". Numbers only: no transcript text and no quotes.

## The machine and the setup

- home2, a homelab Ubuntu server: 12 cores, 15 GB RAM, no GPU. Other services ran on it
  during the test.
- The code came as a git bundle of `main` at `638b4e8` (PR #56, `avatar rebuild`), cloned
  into a clean test folder. No GitHub access was used on the server.
- `uv sync` with Python 3.12; the uv cache, Python, Hugging Face cache and the library all
  lived inside the test folder. The bge-m3 model download was 2.2 GB.
- `mindavatar doctor`: yt-dlp, the JS runtime (node 24), ffmpeg and git ok; no GPU.

## The runs

| Run | What | Result |
| --- | --- | --- |
| Dry run | `avatar rebuild --avatar-id jensen-huang --dry-run` | 321 to register, 299 to fetch, nothing written |
| Trial | `--limit 3`, in its own `_rebuild-trial-*` folder | 3 fetched, 3 marked, 3 good, 91 statements, index of 91 |
| Full | `avatar rebuild --avatar-id jensen-huang` | below; about 3 h 55 min |

The full run took about 1 h 35 min for the captions (the existing pace, about 3 talks a
minute), and about 2 h 20 min for the index on the CPU. YouTube asked for no bot check:
no rate limit and no fetch errors.

## Full run: numbers

| Count | home2 rebuild | PC library (the source of the recipe) |
| --- | --- | --- |
| Sources in the recipe | 321 (299 YouTube, 22 other) | 321 |
| YouTube talks with a transcript | 290 (captions) | 297 (289 captions, 8 speech-to-text) |
| Talks with no transcript (no captions) | 9 | 2 |
| Talks gone from YouTube | 0 | - |
| Other sources (13 calls, 8 articles, 1 book) | not fetched (YouTube only) | read by their own readers |
| Speaker marks applied from `speakers.jsonl` | 290 | 297 marked by model workers |
| Share of time marked "unsure" | 8.2% | - |
| Quality good / poor | 286 / 4 | - |
| Held out for the score | 20 | 20 |
| Statements | 13,229 | 14,041 |
| Sources with statements | 258 | 285 |
| Words in statements | 1,431,302 | 1,515,679 |
| Index statements | 13,229 | 14,041 |

The home2 build has 94% of the statements of the PC build. The gap comes from the 22
sources that are not YouTube, and from the 8 talks the PC transcribed with speech-to-text,
which the rebuild does not run.

The recipe stayed as it came: no recipe file was rewritten, and `git status` in the clone
was clean after the run. The map, `score.json` and `holdout.json` were used unchanged; the
fidelity score was not measured again (that needs model jobs).

## Checks on the rebuilt avatar

- `avatar verify --avatar-id jensen-huang`: passed, 14 checks pass, 1 skipped
  (`counts-match`: avatar.yaml has no counts).
- `ask --avatar-id jensen-huang --question "What does Jensen Huang think about accelerated
  computing?"`: answered with the label, 5 sourced statements, each with a YouTube link and
  a time, and 11 lines of the belief map. No source line was needed.

## Left on the server

The test folder holds 13 GB (7.2 GB the virtual environment with torch, 4.3 GB the
Hugging Face cache, 0.9 GB the uv cache, 0.3 GB the library). It can be deleted as a whole.
