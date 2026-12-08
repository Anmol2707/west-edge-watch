# West Edge availability watcher

Watches West Edge (1430 2nd Ave, Seattle) for units in the **1508 line** and for
any 2BR priced like a pricing-engine mistake, and emails you the moment one shows up.

## What it watches

Availability is read from the Greystar property page, which server-renders every
available unit with its number, floorplan, square footage, availability date and
full rent matrix — no API key, no browser automation:

```
https://www.greystar.com/properties/seattle-wa/west-edge-apartments/floorplans
```

### The "08" line, resolved

Units ending in `08` are **two different apartments**:

| Plan | Floors | Size | Beds | Notes |
|------|--------|------|------|-------|
| `T08` | 9+ (tower) | 1,362 sf | 2BR / 2BA | **This is 1508's line** |
| `P08` | 2–8 (podium) | 852 sf | 1BR / 1BA | Different apartment |

The email shows **only `T08`** — the podium 1-beds were pure noise. Alerts still
cover any mispriced 2BR anywhere in the tower (see below), which appear in a
separate "not T08" block only when they exist.

Email is sent as HTML with a plain-text alternative. Gmail renders `text/plain`
in a proportional font, which destroys column alignment, so the tables are real
HTML tables.

### Alert rules

Email fires immediately when either is true:

1. A `T08` unit (the 1508 line) is listed at or under the threshold.
2. **Any** 2BR+ unit is listed at or under the threshold — this is the real
   glitch-catcher, since a mispriced 2BR anywhere in the tower is worth grabbing.

Threshold defaults to **$3,700**. Normal T08 rent is ~$4,900–5,400, so anything
under $3,700 is either a genuine deal or the same pricing bug you caught before.

De-dup: an alert for `unit@price` fires once. If the price *changes*, it re-fires.

## Schedule

Runs entirely in **GitHub Actions** — nothing depends on this Mac being awake.

| Time (Pacific) | Behavior |
|----------------|----------|
| 07:12 | check + **daily digest email** |
| 10:08, 12:22, 14:41, 16:17, 19:33 | email **only** on a hit |

One email a day normally; an extra one the moment a unit lands under the
threshold. Off-the-hour minutes on purpose — the pricing engine and everyone
else's scrapers cluster on `:00`.

Cron is **UTC and ignores DST**. Times are set for PST (UTC-8); after
8 Mar 2027 they land an hour later local, which is harmless here.

## Optional: running locally too

The repo still contains everything needed to run on a Mac via `launchd`
(`run_check.sh` works standalone), but the local watcher is **not installed** —
GitHub Actions covers it. To add it back, write a plist calling `run_check.sh`
and store the app password per below.

## The app password (local runs only)

Email goes out over Gmail SMTP. The password is never stored in this repo — it
lives in your login keychain. Create a Google **app password**
(<https://myaccount.google.com/apppasswords>), then store it yourself:

```bash
./set_password.sh
```

It prompts twice with hidden input, strips spaces, and rejects an implausible
value. Use it rather than calling `security` by hand: with
`add-generic-password`, `-w` **must be the last argument** to prompt, and
anything following `-w` is silently taken as the password — writing `-w -U`
stores the literal string `-U` and leaves the update flag off, so later attempts
fail with "item already exists". Verify:

```bash
cd /Users/anmolmalhotra/Desktop/claude/agent && python3 -I west_edge_check.py | python3 -I notify.py
```

## Usage

```bash
# What's available right now, as the email would read
python3 -I west_edge_check.py --text

# Preview the exact email (plain-text form)
python3 -I west_edge_check.py | python3 -I notify.py --dry-run

# Dump the HTML email to ~/.west-edge-watch/preview.html to open in a browser
python3 -I west_edge_check.py | python3 -I notify.py --write-html

# Simulate an alert at a higher threshold
python3 -I west_edge_check.py --threshold 5000 --no-state --text

# Preview the email without sending
python3 -I west_edge_check.py | python3 -I notify.py --dry-run

# Force one scheduled run now
./run_check.sh --digest
```

### Files

| Path | Role |
|------|------|
| `west_edge_check.py` | Fetch, parse, apply rules, emit JSON report |
| `notify.py` | Gmail SMTP sender (reads keychain, retries transient failures) |
| `set_password.sh` | Stores the app password in the keychain, safely |
| `run_check.sh` | One scheduled run: alert vs. digest vs. silent |
| `com.anmol.westedge*.plist` | launchd schedules |
| `~/.west-edge-watch/watch.log` | Run log |
| `~/.west-edge-watch/state.json` | Alert de-dup state |

### Tuning

Change the threshold in **both** plists (`WEST_EDGE_THRESHOLD`), then reload:

```bash
launchctl bootout gui/$(id -u)/com.anmol.westedge && launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.anmol.westedge.plist
```

Add check times by adding `<dict>` entries to `StartCalendarInterval` in
`com.anmol.westedge.plist`.

### Turning it off

Disable the workflow: repo -> Actions -> "West Edge watch" -> `...` -> Disable
workflow. Or delete `.github/workflows/watch.yml`.

## Running in GitHub Actions (laptop-independent)

`launchd` only runs while the Mac is awake. This Mac sleeps after 1 minute on
battery, and launchd fires a missed `StartCalendarInterval` job **once** on wake,
not once per missed window — so a closed lid means missed checks. The Actions
workflow covers that.

`.github/workflows/watch.yml` runs the same six checks in GitHub's cloud. Both
watchers can run together: de-dup state is per-watcher, so you may get one
duplicate alert, which is the right trade against missing a unit.

### Setup

1. **Add the SSH key** at <https://github.com/settings/ssh/new> — paste
   `~/.ssh/id_ed25519.pub`.
2. **Create a private repo** at <https://github.com/new>, named
   `west-edge-watch`, with no README/licence/gitignore.
3. **Push:**
   ```bash
   git remote add origin git@github.com:<you>/west-edge-watch.git && git push -u origin main
   ```
4. **Add the app password** as a repo secret named `WEST_EDGE_APP_PASSWORD`
   (Settings -> Secrets and variables -> Actions -> New repository secret).
   Optionally set a repo *variable* `WEST_EDGE_TO` to mail a different address.
5. **Test it** from the Actions tab -> "West Edge watch" -> Run workflow.

### Notes

- Cron is **UTC and ignores DST**. The times are set for PST (UTC-8); after
  8 Mar 2027 they land an hour later local.
- GitHub may delay scheduled runs by several minutes under load, and skips
  schedules on repos with no activity for 60 days — the state commits keep it active.
- De-dup state is committed back to `state.json`, because a runner's `$HOME` is
  wiped between runs; without it you'd get the same alert on all six checks.
  `concurrency` plus a rebase-retry prevents two runs clobbering each other.
- The app password is only ever a GitHub secret or a keychain entry; it is never
  committed. `notify.py` reads `WEST_EDGE_APP_PASSWORD` first, then the keychain.

## Known limits

- **Booking is not automated.** The watcher gets you the unit and a direct link;
  signing the lease is yours. An agent that auto-signs a lease is a liability, not
  a feature.
- If the Mac is asleep at a scheduled minute, launchd runs the job on wake. Deep
  sleep overnight can delay the 07:12 digest.
- `run_check.sh` exits with the **email send** status, not whatever ran last.
  `osascript` (the macOS notification) is skipped when absent and can never
  decide the exit code — it returns 127 on a Linux runner, which previously
  failed the whole workflow on the alert path even though the email had sent.
- The parser depends on Greystar's page shape. If they change it, the script exits
  non-zero and the next digest emails you "check FAILED" rather than failing quietly.
- Rent shown is base rent; it excludes the ~$6/mo required fees, parking and utilities.
