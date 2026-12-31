## Usage

Firefly III for personal finance on the Docker VM, with bank statements imported from a folder.

## Structure

```
firefly
├── .github
│   └── workflows
├── AGENTS.md
├── docker-compose.yml
├── firefly.env
└── import-bankstatement
    ├── config.json
    ├── import_bankstatement
    │   └── readers
    └── tests
```

- **workflows** - a change on `main` publishes the import image.
- **docker-compose.yml** - the whole stack, deployed as a Portainer stack from this repo. It needs no variables.
- **firefly.env** - the optional settings: Telegram messages, mail, AI guess, folders and port.
- **import-bankstatement** - reads new statements every hour, sorts each line into a category and adds it to Firefly.
  - **config.json** - built-in accounts, categories and rules.
  - **readers** - one per statement it knows: POSB savings, POSB credit card, OCBC savings.

## Containers

```
firefly
├── firefly
├── firefly-db
├── firefly-cron
├── firefly-init
├── firefly-token
└── firefly-import-bankstatement
```

- **firefly** - the app, at `http://<host-ip>:3033`. The first account registered is the owner.
- **firefly-db** - the database, updated by hand. Watchtower updates the app, the token and the import.
- **firefly-token** - gives the import its access, shown as `import-bankstatement` under Options > Profile > OAuth: leave it.

## Data

```
/mnt/sec/apps/firefly
├── secrets
├── db
├── upload
└── import-bankstatement
    ├── merchants.json
    └── config.json
/mnt/sec/media/shared/@apphub/firefly/statements
```

- **firefly** - back up this whole folder; everything else is rebuilt from this repo.
- **secrets** - keys made on the first start and kept across reinstalls. Lose them and the database cannot be opened.
- **merchants.json** - your own shop-to-category list: drop it in the statements folder once and it is copied here.
- **config.json** - optional, your own copy: it replaces the built-in one.
- **statements** - drop statements here. Files stay where they are and no line is ever added twice.

## Import

```
docker exec firefly-import-bankstatement import-bankstatement
├── check
├── dry-run
└── run
```

- **check** - what it can see: readers, folder, Firefly, Telegram.
- **dry-run** - prints what the next run would add and changes nothing.
- **run** - imports now instead of waiting for the hour.

- **Review** - a line it cannot place is tagged `needs-review` in Firefly; everything it adds is tagged `import-bankstatement`.
- **Refused** - a statement whose balances do not add up, or from an unknown bank, is reported and not imported.
- **Telegram** - set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` for a message after each import.
- **AI guess** - off unless `AI_GUESS=on`; it sends only the line's text, amount and the category names.

## References

- [Firefly III](https://www.firefly-iii.org/)
