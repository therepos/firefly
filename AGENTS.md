# Notes for anyone changing this repo

For people and coding agents. The README is the owner's recall notes; this file covers how the stack is
built, deployed and tested, and the rules it follows.

<!-- BEGIN shared: only edit in therepos/.github -->
## Shared rules

Only edit in therepos/.github.
These apply in every therepos repo. This repo's own rules, outside this section, win where they differ.

### Owner

- The owner is non-technical. Discuss first and show a plan or mock; change nothing until the owner says "build".
- Answer with the conclusion in plain words, one to three sentences. Explain only when asked.
- Say what was verified and what was not, and name what the owner should try: most things cannot be tested from here.
- When the owner corrects a name, wording or format, apply it everywhere in the same change and record the rule
  in AGENTS.md, so it is not corrected twice.
- Before adding a rule to a repo, read the shared rules: if it is already there, add nothing; if it holds for
  every repo, add it in therepos/.github.
- When a new technical term comes up, propose a one-line entry for GLOSSARY.md in therepos/.github: it is the owner's
  recall aid for technical words, not for everyday ones.
- On a voice call, do not read results aloud: say they are in the chat, and keep the talk for discussing the approach.

### Documents

- Recall notes are written for the owner: README.md, docs/ and guides. Rules are written for assistants: AGENTS.md.
- History, reasons and plans go in AGENTS.md or log.md, never in recall notes.
- Recall notes start at `## Usage` with no title, use `##` headings only, and end with References, then Resources.
- Usage is one line: what it does and where.
- A tree shows names only, with nothing beside the lines. Notes go under the tree, in its order, as
  `- **label** - text`.
- A note is one line, about 100 characters and 180 at most. It opens with a plain word, never code.
- A note says what the item is for, or the one thing easily forgotten. Leave out what the name already says.
- `ci-readme.yml` checks recall notes with `.github/scripts/lint-readme.py` from therepos/.github.

### Files

- AGENTS.md sits at the repo root. CLAUDE.md holds only `@AGENTS.md`, so every assistant reads the same rules.
- Workflows are named `ci-<name>.yml`. Helpers used only by workflows live in `.github/scripts/`.
- Interface text is for non-technical users: short labels, no jargon, errors that say what to do.

### App icons

- A guide, not a formula: the owner likes an icon that feels subtly raised without trying hard.
- The mark is flat: one bold shape in few colours, with no glow, gradient or depth drawn on it.
- The raised feel comes from the tile: choose one whose edge the phone can show. A dark tile fades softly from
  top to bottom and is never pure black, which hides the edge.
- Draw it at the scale of the other therepos icons, and mock it beside them on a light and a dark wallpaper
  before building.

### Safety

- Never commit tokens, passwords, LAN IPs, serial numbers, MAC addresses or personal data: most repos are public.
  Write `<host-ip>` in examples.
- No AI model names in commits, comments or docs.
- Push to `main` only as this repo's own rules say; with no rule, ask first. In some repos a push to `main`
  publishes a release.
- Run negative tests on a temp copy, never via `git checkout`, which drops uncommitted edits.
- Check each edit landed before reporting it.
- In cloud sessions use `gh api repos/...`: `gh pr` and other GraphQL commands are blocked there.
<!-- END shared -->

## Naming

The app is the official Firefly III, unchanged; what this repo adds are tools around it. So the repo is
`firefly3-mod` (the owner's `<upstream>-mod` rule, as `immich-mod`) and everything else says `firefly3`, the
upstream name: the stack, the app container `firefly3`, the other containers (`firefly3-db`, `firefly3-cron`,
`firefly3-init`, `firefly3-token`), `firefly3.env`, the data folder `/mnt/sec/apps/firefly3` and the installer
`setup-firefly3.sh` in therepos/proxmox. Never plain `firefly`, which reads as an app of our own.

Tools are named `<function>-<doc type>`: `import-bankstatement` today, more `import-<doc type>` tools
later. The folder, compose service and command use that name; the container and image add the `firefly3-`
prefix (`firefly3-import-bankstatement`, `ghcr.io/therepos/firefly3-import-bankstatement`), one image per tool
rather than one `firefly3-mod` image; the Python package uses underscores. Settings keep the `FIREFLY_`
prefix (`FIREFLY_DATA`, `FIREFLY_PORT`), and the token file keeps its name `firefly-token`.

## Rules

1. **Reinstallable from scratch.** Everything except data and secrets is in this repo. Data lives
   under `FIREFLY_DATA`. The stack needs no variables: `init` makes the secrets as files in
   `FIREFLY_DATA/secrets` on first start, and `firefly3-token` writes the import's Firefly token
   to `FIREFLY_DATA/import-bankstatement/firefly-token`. Secrets are never committed. `init` starts
   nothing on a database that has no secrets of this stack (another Firefly III in the same folder).
2. **Nothing personal in the repo.** It is public. No account numbers, statements, merchant history
   or tokens. Tests use made-up data.
3. **Never lose or double a transaction.** Balances are checked before importing; every split has an
   `external_id`, and Firefly's duplicate-hash check is on.
4. **Quiet unless there is news.** Telegram hears about imports, lines that need review, and problems
   (a refused token at most once a day, Firefly down after 3 runs in a row).
5. **AI is optional and off by default.** Nothing depends on it.

## Where things live

| Path | What |
|---|---|
| `docker-compose.yml` | The whole stack: Firefly, MariaDB, cron, `import-bankstatement` |
| `firefly3.env` | Every setting, with hints |
| `import-bankstatement/Dockerfile` | `import-bankstatement` image; the build runs the tests |
| `import-bankstatement/config.json` | Built-in accounts, transfer rules, categories, keyword rules |
| `import-bankstatement/import_bankstatement/importer.py` | One run: find new files, read, check, classify, add |
| `import-bankstatement/import_bankstatement/readers/` | One module per bank statement format |
| `import-bankstatement/import_bankstatement/classify.py` | Learned from Firefly → merchant list → keywords → AI |
| `import-bankstatement/import_bankstatement/transfers.py` | Card payments and wallet top-ups as transfers, paired once |
| `import-bankstatement/import_bankstatement/opening.py` | Each account's opening balance from its earliest statement |
| `import-bankstatement/import_bankstatement/service.py` | The container loop and Telegram messages |
| `import-bankstatement/tests/` | Tests, run in the image build and in CI |
| `.github/workflows/ci-build.yml` | Checks the compose file, builds, tests; publishes on `main` |

## A reader

A module in `readers/` with `NAME`, `ACCOUNT` (a key of `accounts` in `config.json`), `detect(path,
text)` returning True for its own statements, and `parse(path, text)` returning the statement with its
lines and opening and closing balances. Add a test with made-up lines in the bank's layout, in plain
and `pdftotext -layout` spacing (see `tests/test_readers.py`).

- Tests and fixtures use made-up data only. Never commit a real statement, an extract of one, or a
  real name, account number or transaction from one.
- `pdftotext -layout` pads the same words with a different number of spaces on each page. Read lines
  with `_common.lines` and search or count phrases in `_common.flat(text)`, never in the raw text, and
  compare names and account numbers only after normalising them.
- A file a reader refused is tried again when the code in `readers/` or `extract.py` changes (the
  readers signature hashes it), so an update with a fixed reader picks it up. Imported files are never
  read again.
- Plain PDF text loses which column an amount was in. Where the statement prints running balances,
  solve the directions against them (`_common.solve_directions`) and check the statement's own totals.
- Card and savings statements carry lines from the month before (and interest posted on the 1st of the
  next month): date them with `_common.year_for`, never the statement's year alone.
- Modules whose name starts with `_` are helpers, not readers.

## Opening balances

`opening.py` sets each statement account's opening balance in Firefly on every run, so installs that
imported before it are corrected without reinstalling or re-adding lines. Each imported file's opening
balance, period, earliest line and transfer lines are kept in `state.json` (`files.<sha>.statement`;
older files are read once more to fill it in). A transfer counts as shown on an account's statements when
it was added from, or paired with, one of its lines.

- The earliest statement by period wins, whatever the file names; an older one added later moves it back.
- The date is the day before the earliest statement's month, or before the earliest line on any of the
  account's statements, whichever is earlier: lines dated before the period must fall after it.
- A card's printed balance is owed, so it goes in negative: the card is an asset account with role `ccAsset`.
- Transfers recorded from another account's statement, dated before this account's statements start and
  on none of them, are already in its opening balance: their effect is taken off and the date moves before them.
- Only an opening balance that is missing, or the one the import set itself (`state.json` `opening`), is
  changed. Wallets have no statements and are left alone.

## Transfers

A transfer goes into Firefly once, from the first of its two lines seen (`transfers.py`). Each recorded
transfer in `state.json` says which statement it was added from (`seen`), its line's `external_id` and the
other side's line once paired (`pair`).

- A line pairs only with a transfer recorded from the other account's statement: same ends and amount, within
  `transfer_match_days`, one to one. Two lines from one account's statements are never the same transfer.
- A repeat of the same line (an overlapping statement) has the same `external_id`: that, not the pairing, stops it.
- Wallets have no statement, so their top-ups never pair.
- Imports before this paired any equal transfer within 5 days, so equal top-ups a few days apart were dropped.
  `Importer.repair` runs once (`state.json` `pairs`): it re-reads every imported file, tells the added lines from
  the old records and Firefly's `external_id`s, pairs again and adds each transfer with no line in Firefly.
  It never changes or deletes a transaction, and a line the records say was added is not added again.
- After a run that changed something, each statement account's balance in Firefly on its latest statement's last
  line date is compared with that statement's closing balance (a card's negative). A transfer whose two sides fall
  either side of that day is allowed for. A difference is reported; `check` prints the comparison.

## Develop

```sh
cd import-bankstatement
python3 -I tests/test_pipeline.py
python3 -I tests/test_readers.py
```

The image build runs the same tests. Pull requests build and test only; `main` publishes.

Firefly's own Data Importer is left out: it can't reach Singapore banks, and statements replace it.
