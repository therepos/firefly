# firefly

[Firefly III](https://www.firefly-iii.org/) for personal finance, set up from scratch, with its own
bank statement import, `import-bankstatement`. Drop statements into one folder; they are read, sorted into categories and
added to Firefly, and Telegram tells you what came in.

One stack, four containers:

| Container | What it does |
|---|---|
| `firefly` | Firefly III itself (`fireflyiii/core`), on port 3033 |
| `firefly-db` | MariaDB 11.8 (LTS) |
| `firefly-cron` | Runs Firefly's daily jobs (recurring transactions, bills) at 03:00 Singapore time |
| `firefly-import-bankstatement` | Imports bank statements (`ghcr.io/therepos/firefly-import-bankstatement`, built from `import-bankstatement/`) |

Tools in this repo are named `<function>-<doc type>`, like `import-bankstatement`, so more
`import-…` tools can join later.

Firefly's own Data Importer is left out: it can't reach Singapore banks, and statements replace it.

## Install

Portainer: **Stacks → Add stack → Repository**

- URL: `https://github.com/therepos/firefly` (public, no sign-in needed)
- Reference: `refs/heads/main`
- Compose path: `docker-compose.yml`
- Environment variables: the ones in [`.env.example`](.env.example). `APP_KEY`, `APP_URL`,
  `DB_PASSWORD` and `STATIC_CRON_TOKEN` are required; the stack refuses to deploy without them.

Or any machine with Docker:

```sh
git clone https://github.com/therepos/firefly && cd firefly
cp .env.example .env   # fill in the required values
docker compose up -d
```

Then:

1. Open Firefly (`APP_URL`, or `http://<host>:3033`) and register the first user. That user is the owner.
2. **Options → Profile → OAuth → Personal Access Tokens → Create new token.** Put it in
   `FIREFLY_TOKEN` and redeploy. Until then `import-bankstatement` waits and says so in its log.
3. Optional: set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` for messages.

The `import-bankstatement` image is published to ghcr when `main` changes. A new ghcr package starts private:
make it public once (**Package settings → Change visibility**), or add a ghcr.io registry in Portainer.

### Where things live

| Host path (default) | Set with | What |
|---|---|---|
| `/mnt/sec/apps/firefly/db` | `FIREFLY_DATA` | Database |
| `/mnt/sec/apps/firefly/upload` | `FIREFLY_DATA` | Attachments uploaded in Firefly |
| `/mnt/sec/apps/firefly/import-bankstatement` | `FIREFLY_DATA` | Import state, merchant list, optional own `config.json` |
| `/mnt/sec/media/shared/@apphub/firefly/statements` | `STATEMENTS_DIR` | Statements you drop in (mounted read-only) |

Back up `FIREFLY_DATA`; everything else can be rebuilt from this repo.

### Update

Watchtower updates `firefly` and `firefly-import-bankstatement`. The database is pinned and updated by hand.

## import-bankstatement

Every hour (`INTERVAL_MINUTES`) it looks in the statements folder:

- Files it has already imported are skipped (tracked by content, so renaming doesn't matter). Files
  stay where you put them. Only `.pdf .csv .txt .tsv .xls .xlsx` are read.
- Each statement is read by the reader for its bank. Its balances are checked before anything is
  added, and a file that doesn't add up is reported instead of imported.
- Card bill payments, the monthly standing instruction to OCBC and wallet top-ups become transfers
  between your own accounts, not spending.
- Each line gets a category: first from how you categorised that merchant before in Firefly, then the
  merchant list, then keyword rules in `config.json`, then (only if you turn it on) an AI model.
  Anything still unknown is tagged `needs-review` in Firefly.
- Everything it adds is tagged `import-bankstatement`. Running it twice never adds a line twice.
- Telegram gets a short summary when something was imported or needs you, and nothing otherwise.

Accounts (created in Firefly on first use): POSB Savings, OCBC Savings, POSB Credit Card, GrabPay
and PayLah wallets.

Statements it reads today: the POSB Everyday Savings statement (DepositAccountStatement_*.pdf), the
DBS/POSB credit card statement with the POSB Everyday Card (CreditCardsConsolidatedStatement_*.pdf) and
the OCBC Statement Savings statement (Consolidated Statement-*.pdf). Other PDFs in the folder, such
as a CPF Investment Scheme statement, are reported as not recognised and left alone.

Categories: Food, Groceries, Retail, Apparel, Travel, Health, Subscriptions, Utilities, Household,
Insurance, Entertainment, Education, Business, Loans, Tax, Other Expenses; income Salary, Interest,
Other Income.

### Your own merchant list and settings

The merchant list (`merchants.json`, shop name → category) is personal, so it isn't in this repo.
Put it in the statements folder once; on start the import copies it into its data folder (it never
overwrites one that is already there). To change accounts, rules or categories, put your own
`config.json` in the data folder; it replaces the built-in one.

### AI guess (off by default)

For lines nothing else can place, set `AI_GUESS=on`, `AI_MODEL` and `AI_API_KEY`. It talks to any
OpenAI-compatible endpoint, OpenRouter unless `AI_BASE_URL` says otherwise. Only the line's text,
amount and the category names are sent.

### Commands

```sh
docker exec firefly-import-bankstatement import-bankstatement check     # what it can see: readers, folder, Firefly, Telegram
docker exec firefly-import-bankstatement import-bankstatement dry-run   # read statements and print what it would add
docker exec firefly-import-bankstatement import-bankstatement run       # import now instead of waiting for the hour
```

### Adding a bank

Add a module to `import-bankstatement/import_bankstatement/readers/` with `NAME`, `ACCOUNT`, `detect()` and
`parse()`, an account in `config.json`, and a test. See [AGENTS.md](AGENTS.md).

## Develop

```sh
cd import-bankstatement
python3 -I tests/test_pipeline.py
python3 -I tests/test_readers.py
```

The image build runs the same tests. Pull requests build and test only; `main` publishes.
