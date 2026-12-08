#!/usr/bin/env python3
"""
Send a West Edge alert email via Gmail SMTP.

The app password is NOT stored in this repo. It lives in the macOS login
keychain under service "west-edge-watch" and is read at send time:

    security add-generic-password -a "<you@gmail.com>" -s west-edge-watch -U -w

(-w last, so it prompts and the password stays out of shell history.)

Reads a JSON report (from west_edge_check.py) on stdin.
"""

import json
import os
import smtplib
import subprocess
import sys
import time
from email.message import EmailMessage

SERVICE = "west-edge-watch"
# `or` not get(k, default): CI passes an empty string for an unset repo
# variable, and that would otherwise win over the default.
ACCOUNT = os.environ.get("WEST_EDGE_FROM") or "anmol.malhotra7@gmail.com"
TO = os.environ.get("WEST_EDGE_TO") or ACCOUNT


def _validate(pw, where):
    """Reject an implausible password loudly rather than as an SMTP auth error."""
    pw = (pw or "").strip()
    if len(pw) < 8 or pw.startswith("-"):
        raise RuntimeError(
            "%s holds an implausible app password (%d chars%s).\n"
            "Gmail app passwords are 16 characters."
            % (where, len(pw), ", starts with '-'" if pw.startswith("-") else ""))
    return pw


def get_password(account=ACCOUNT, service=SERVICE):
    """Env var first (GitHub Actions secret), then the macOS keychain (local)."""
    env = os.environ.get("WEST_EDGE_APP_PASSWORD")
    if env:
        return _validate(env.replace(" ", ""), "WEST_EDGE_APP_PASSWORD")

    try:
        out = subprocess.run(
            ["security", "find-generic-password", "-a", account, "-s", service, "-w"],
            capture_output=True, text=True, timeout=15,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "No WEST_EDGE_APP_PASSWORD set and no `security` command "
            "(not macOS?). Set the env var / repo secret.")
    except Exception as e:
        raise RuntimeError("keychain lookup failed: %s" % e)

    if out.returncode != 0:
        raise RuntimeError(
            "No app password found. Either set WEST_EDGE_APP_PASSWORD, or "
            "store one locally with ./set_password.sh")
    return _validate(out.stdout, "Keychain")


# Back-compat alias.
keychain_password = get_password


def _build(subject, body, html, to, sender):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    return msg


def _send_once(msg, sender, pw, use_ssl=False):
    if use_ssl:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
            s.login(sender, pw)
            s.send_message(msg)
    else:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
            s.ehlo()
            s.starttls()
            s.ehlo()
            s.login(sender, pw)
            s.send_message(msg)
    return True


def send(subject, body, html=None, to=TO, sender=ACCOUNT, attempts=4):
    """Send, retrying transient SMTP failures.

    Gmail intermittently drops the STARTTLS handshake. A lost alert defeats the
    whole watcher, so retry with backoff and fall back to implicit TLS on 465.
    Auth failures are permanent — fail fast on those instead of hammering.
    """
    msg = _build(subject, body, html, to, sender)
    pw = get_password()
    last = None
    for i in range(attempts):
        use_ssl = i % 2 == 1          # alternate 587/STARTTLS and 465/SSL
        try:
            _send_once(msg, sender, pw, use_ssl=use_ssl)
            if i:
                print("notify: succeeded on attempt %d (%s)"
                      % (i + 1, "465/SSL" if use_ssl else "587/STARTTLS"),
                      file=sys.stderr)
            return True
        except smtplib.SMTPAuthenticationError as e:
            raise RuntimeError(
                "Gmail rejected the app password (%s). Re-store it with "
                "./set_password.sh" % e.smtp_code)
        except (smtplib.SMTPException, OSError) as e:
            last = e
            if i < attempts - 1:
                time.sleep(2 ** i * 3)   # 3s, 6s, 12s
    raise RuntimeError("all %d send attempts failed; last: %s: %s"
                       % (attempts, type(last).__name__, last))


def main():
    raw = sys.stdin.read()
    try:
        rep = json.loads(raw)
    except Exception:
        print("notify: stdin was not JSON", file=sys.stderr)
        return 1

    subject = rep.get("subject") or "West Edge watcher"
    body = rep.get("body") or "(no body)"

    if "--dry-run" in sys.argv:
        print("To: %s\nFrom: %s\nSubject: %s\n\n%s" % (TO, ACCOUNT, subject, body))
        return 0

    if "--write-html" in sys.argv and rep.get("html"):
        out = os.path.expanduser("~/.west-edge-watch/preview.html")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "w") as f:
            f.write(rep["html"])
        print("wrote %s" % out)
        return 0

    try:
        send(subject, body, rep.get("html"))
    except Exception as e:
        print("notify: send failed: %s" % e, file=sys.stderr)
        return 1
    print("notify: sent -> %s" % TO)
    return 0


if __name__ == "__main__":
    sys.exit(main())
