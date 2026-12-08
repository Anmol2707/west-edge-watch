#!/bin/bash
# Store the Gmail app password for the West Edge watcher in the login keychain.
# Avoids the `security` flag-order trap: -w must come last to prompt, and
# anything after it is silently taken as the password.

set -uo pipefail

ACCOUNT="${WEST_EDGE_FROM:-anmol.malhotra7@gmail.com}"
SERVICE="west-edge-watch"

echo "Gmail app password for $ACCOUNT"
echo "(create one at https://myaccount.google.com/apppasswords — needs 2FA on)"
echo "Spaces are fine; they'll be stripped. Input is hidden."
echo

read -rs -p "App password: " PW1; echo
read -rs -p "Again:        " PW2; echo
echo

PW1="${PW1//[[:space:]]/}"
PW2="${PW2//[[:space:]]/}"

if [[ "$PW1" != "$PW2" ]]; then
  echo "Mismatch — nothing stored." >&2; exit 1
fi
if [[ -z "$PW1" ]]; then
  echo "Empty — nothing stored." >&2; exit 1
fi
if [[ "$PW1" == -* ]]; then
  echo "Starts with '-' — that's a flag, not a password. Nothing stored." >&2; exit 1
fi
if [[ ${#PW1} -ne 16 ]]; then
  echo "Warning: got ${#PW1} characters; Gmail app passwords are 16." >&2
  read -r -p "Store it anyway? [y/N] " OK
  [[ "$OK" =~ ^[Yy]$ ]] || { echo "Nothing stored." >&2; exit 1; }
fi

if security add-generic-password -a "$ACCOUNT" -s "$SERVICE" -U -w "$PW1"; then
  echo "Stored (${#PW1} chars) for $ACCOUNT under service '$SERVICE'."
else
  echo "Keychain write failed." >&2; exit 1
fi
unset PW1 PW2
