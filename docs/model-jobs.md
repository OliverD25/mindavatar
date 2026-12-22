# Model jobs

Some build steps need an AI model to read text. Examples: sort video
candidates by title, mark which transcript pieces are the person's own
words. The code never calls a model. It writes the work into files, and a
worker does it. This keeps the model replaceable (constitution: no paid
service without the owner's yes).

## A batch

A batch is a folder in the private library: `<library>/_jobs/<batch-id>/`.
The batch id looks like `b_20261215_1a2b3c4d`. It never goes into git,
because the items can hold copyrighted transcript text.

- `batch.json`: the kind, the avatar (or null), the time, a one-line note and
  the number of items.
- `items.jsonl`: one line per item: `item_id` and `input`.
- `results.jsonl`: appended by the worker, one line per result: `item_id`,
  `output` or `error`, the time and the worker name. A new line for an item
  that had an `error` replaces it. An item that has an `output` is final.

## The life of a batch

1. A build step creates the batch with `create_batch` (in
   `core/model/batches.py`).
2. A worker works it: `job show`, then `job next` and `job submit` in a loop.
3. The build step reads the answers with `read_results`.

The commands `job list`, `job show`, `job next` and `job submit` are the
door for workers. There is no command to create a batch: build steps do that
in code.

A wrong output is corrected with `job submit --replace` (added 2026-12-16,
after a helper marked a guest's book reading as the person's words). The new
line is added to `results.jsonl` with `"replaced": true`; the old line stays,
and the newest line of an item is the one that counts.

## Skipped items

A build step may take pending items out of the work, for example when the
source of an item was rejected after the batch was made. `skip_items` appends
the item ids to `skipped.jsonl` in the batch folder. `job next` no longer
hands a skipped item out, and `batch_status` counts it under `skipped`, not
under `pending`. A skipped item has no result, and nothing is deleted. Today
only `source speakers --drop-items` does this.

## Add a job kind

1. Write two pydantic models: the input of one item and the output for it.
2. Create a `JobKind` (defined in `core/model/kinds.py`) with a name in lower case with
   dashes, the `instructions` the worker follows for every item, the two
   models and a `model_hint` (`cheap`, `normal` or `strong`).
3. Call `register_kind(kind)` when the module of the build step is imported.

## The worker today

The worker is the Claude Code skill `model-worker`
(`.claude/skills/model-worker/SKILL.md`). It runs on the owner's
subscription. Another worker, for example an API client, only has to use the
same four commands.
