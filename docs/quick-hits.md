# Quick-Hit Mode

When starting on a new host or web app, you rarely want 50,000 guesses right away. You want the **~100 highest-probability target-named paths** proven across real bug bounty disclosures (HackerOne, Nuclei `exposures/backups`, Fuzzuli, and Assetnote writeups).

## Single-Word / Single-Domain Invocation

```bash
# Pipe directly into ffuf
./wordlist-gen quick acme.com | ffuf -u "https://acme.com/FUZZ" -w -

# Inspect ranked scores & pattern IDs before sending traffic
./wordlist-gen quick app.acme.com --preview

# Save for Burp Intruder
./wordlist-gen quick someapp -o rendered/someapp-quick.txt

# Short alias (`q`) + optional technology stack
./wordlist-gen q acme.com -t wordpress --limit 120
```

!!! tip "Also available in the TUI"
    Launch `./wordlist-gen`, press **`n`** to enter a domain or app name, then press **`p`** to toggle **`QUICK (bounty high-yield)`**.

## Domain-Aware Expansion

Passing a domain or URL (`app.acme.com` or `acme.com`) automatically expands into the hostname archive conventions seen most frequently on production servers:

| Input | Derived Forms (weighted) | Where Used |
| --- | --- | --- |
| `acme.com` | `acme.com`, `acme`, `acme_com`, `acme-com`, `acmecom` | `path` (all), `subdomain`/`auth`/`api` (`acme` only) |
| `app.acme.com` | `app.acme.com`, `acme`, `acme.com`, `app`, `app-acme`, `acme_com`, `app_acme_com` | `path` (all), `subdomain`/`auth`/`api` (non-TLD forms only) |
| `someapp` | `someapp` | All contexts verbatim |

Pass `--exact` if you want to skip expansion and test the literal string only.

## The 14 Universal `quick` Path Patterns

| Pattern ID | Template | Example Outputs |
| --- | --- | --- |
| `path.archive.direct` | `{name}.{archive_ext}` | `acme.com.zip`, `acme.zip`, `acme.tar.gz` |
| `path.db.direct` | `{name}.{db_ext}` | `acme.com.sql`, `acme.sql.gz`, `someapp.sqlite3` |
| `path.backup.direct` | `{name}.{bak_ext}` | `acme.com.bak`, `someapp.bak`, `someapp.old` |
| `path.archive.backup_suffix` | `{name}{sep:file}backup.{archive_ext}` | `acme.com-backup.zip`, `someapp_backup.tar.gz` |
| `path.archive.backup_prefix` | `backup{sep:file}{name}.{archive_ext}` | `backup-acme.com.zip`, `backup_someapp.zip` |
| `path.db.suffix` | `{name}{sep:file}db.{db_ext}` | `acme_db.sql`, `someapp-db.sql.gz` |
| `path.db.prefix` | `db{sep:file}{name}.{db_ext}` | `db_acme.sql`, `db-someapp.sql.gz` |
| `path.backup_dir.archive` | `{backup_dir}/{name}.{archive_ext}` | `backup/acme.com.zip`, `backups/someapp.tar.gz` |
| `path.config.env_dot` | `.env.{name}` | `.env.acme`, `.env.acme.com` |
| `path.config.env_ext` | `{name}.env` | `acme.env`, `acme.com.env` |
| `path.config.suffix` | `{name}{sep:file}config.{config_ext}` | `acme-config.json`, `someapp_config.yml` |
| `path.archive.year` | `{name}{sep:file}{date:year}.{archive_ext}` | `someapp-2026.zip`, `acme_2025.tar.gz` |
| `path.clone.env_suffix` | `{name}{sep:file}{env}` | `someapp-dev`, `someapp-staging`, `someapp-old` |
| `path.logs.exact` | `{name}.log` | `acme.com.log`, `someapp.log` |

### Tech Stack Overlays

Adding `-t/--tech` layers in only the 1–2 highest-ROI patterns for that stack (plus implied stacks):

- **`-t wordpress`** (implies `php`, `mysql`): `wp-config-{name}.php.bak`, `wp-content/uploads/{name}.zip`, `{name}.php~`, `.{name}.php.swp`, `mysqldump_{name}.sql.gz`
- **`-t spring`** (implies `java`): `application-{name}.yml`, `application-{name}.properties`, `{name}.war`
- **`-t iis-asp`** (implies `windows`): `Web.{name|pascal}.config`, `appsettings.{name|pascal}.json`
- **`-t aem`** (implies `java`): `content/{name}.infinity.json`, `content/{name}.1.json`
- **`-t node`**: `{name}.js.map`, `.env.{name}.local`
- **`-t k8s`**: `{name}-secrets.yaml`

### Quick-Hit on Non-Path Contexts

`quick` works on every context by passing `-c`:

```bash
./wordlist-gen quick apple -c function -t php --style snake
./wordlist-gen quick invoice -c api
./wordlist-gen quick invoice -c param
./wordlist-gen quick acme.com -c subdomain
./wordlist-gen quick acme.com -c auth
```

To inspect every pattern tagged `quick` in your database:

```bash
./wordlist-gen patterns list --tag quick
```
