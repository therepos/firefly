# Notes for anyone changing this repo

For people and coding agents. The README covers using and deploying it; this file covers how it is
built and the rules it follows.

## Rules

1. **Reinstallable from scratch.** Everything except data and secrets is in this repo. Data lives
   under `FIREFLY_DATA`; secrets are stack environment variables and are never committed.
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
| `docker-compose.yml` | The whole stack: Firefly, MariaDB, cron, statement import |
| `.env.example` | Every setting, with hints |
| `statements/Dockerfile` | Statement import image; the build runs the tests |
| `statements/config.json` | Built-in accounts, transfer rules, categories, keyword rules |
| `statements/firefly_statements/importer.py` | One run: find new files, read, check, classify, add |
| `statements/firefly_statements/readers/` | One module per bank statement format |
| `statements/firefly_statements/classify.py` | Learned from Firefly → merchant list → keywords → AI |
| `statements/firefly_statements/transfers.py` | Card payments and wallet top-ups as transfers |
| `statements/firefly_statements/service.py` | The container loop and Telegram messages |
| `statements/tests/` | Tests, run in the image build and in CI |
| `.github/workflows/docker.yml` | Checks the compose file, builds, tests; publishes on `main` |

## A reader

A module in `readers/` with `NAME`, `ACCOUNT` (a key of `accounts` in `config.json`), `detect(path,
text)` returning True for its own statements, and `parse(path, text)` returning the statement with its
lines and opening and closing balances. Add a test with made-up lines in the bank's layout.
