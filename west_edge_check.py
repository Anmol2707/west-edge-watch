#!/usr/bin/env python3
"""
West Edge (1430 2nd Ave, Seattle) availability watcher.

Scrapes the server-rendered unit data off the Greystar property page and
reports:
  1. Which units ending in "08" are available.
  2. Whether anything is priced under the alert threshold (glitch watch).

Outputs a JSON report on stdout:
  {"alert": bool, "subject": str, "body": str, "units": [...], ...}

Exit codes: 0 = ran fine, 2 = fetch/parse failure (report still emitted).
"""

import argparse
import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.request

URL = "https://www.greystar.com/properties/seattle-wa/west-edge-apartments/floorplans"
PROPERTY_URL = "https://www.greystar.com/west-edge-apartments-seattle-wa/p_16665"
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Alert if any watched unit's cheapest advertised rent is at or under this.
DEFAULT_THRESHOLD = 3700

# Unit 1508's line. Podium "08" units (floors 2-8, plan P08) are 1-bed/852sf
# and are NOT the same apartment, so they're reported but not price-alerted
# unless --include-podium-08 is passed.
TOWER_FLOOR_MIN = 9

# Overridable so CI can keep state inside the repo (a runner's $HOME is wiped
# between runs, which would re-alert the same unit on every check).
STATE_PATH = os.environ.get(
    "WEST_EDGE_STATE", os.path.expanduser("~/.west-edge-watch/state.json"))


# ---------------------------------------------------------------- fetch/parse

def fetch(url=URL, timeout=30):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def parse(html):
    """Pull the units array and the floorplan -> bed/bath map out of the page."""
    # The page is a Next.js app; unit records are embedded in the RSC flight
    # payload with escaped quotes.
    flat = html.replace('\\"', '"')

    floorplans = {}
    for m in re.finditer(r'"floorplans":\[\{.*?\}\]', flat):
        try:
            arr = json.loads("[" + m.group(0).split("[", 1)[1])
        except Exception:
            continue
        for fp in arr:
            if isinstance(fp, dict) and "label" in fp:
                floorplans[fp["label"]] = {
                    "beds": fp.get("bedroomCount"),
                    "baths": fp.get("bathroomCount"),
                }

    units = []
    for m in re.finditer(r'\{"area":\d+,"availableOn".*?"unitNumber":"\d+"\}', flat):
        try:
            units.append(json.loads(m.group(0)))
        except Exception:
            continue

    # de-dup by unitId (payload can repeat records)
    seen = {}
    for u in units:
        seen[u.get("unitId") or u.get("unitNumber")] = u
    return list(seen.values()), floorplans


def term_price(unit, term=12):
    """Cheapest rent in the matrix for a given lease term in months."""
    mx = unit.get("rentMatrix") or {}
    vals = [v for k, v in mx.items() if k.endswith("-%02d" % term) and isinstance(v, (int, float))]
    return min(vals) if vals else None


def enrich(units, floorplans):
    out = []
    for u in units:
        num = str(u.get("unitNumber", ""))
        plan = u.get("floorPlanLabel", "")
        fp = floorplans.get(plan, {})
        try:
            floor = int(u.get("floorShortLabel") or num[:-2] or 0)
        except ValueError:
            floor = 0
        out.append(
            {
                "unit": num,
                "plan": plan,
                "beds": fp.get("beds"),
                "baths": fp.get("baths"),
                "sqft": u.get("area"),
                "floor": floor,
                "min_rent": u.get("minPrice"),
                "max_rent": u.get("maxPrice"),
                "rent_12mo": term_price(u, 12),
                "available_on": u.get("availableOn"),
                "ends_08": num.endswith("08"),
                "tower_08": num.endswith("08") and floor >= TOWER_FLOOR_MIN,
            }
        )
    out.sort(key=lambda x: (x["min_rent"] is None, x["min_rent"]))
    return out


# ---------------------------------------------------------------------- state

def load_state(path=None):
    try:
        with open(path or STATE_PATH) as f:
            return json.load(f)
    except Exception:
        return {"alerted": {}}


def save_state(state, path=None):
    path = path or STATE_PATH
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, path)


# ----------------------------------------------------------------- reporting

def money(v):
    return "n/a" if v is None else "$%s" % format(int(v), ",")


def _rows(units):
    return [
        (u["unit"], str(u["floor"]), money(u["min_rent"]),
         money(u["rent_12mo"]), u["available_on"] or "?")
        for u in units
    ]


HDRS = ("Unit", "Floor", "Best rent", "12-mo", "Available")


def _text_table(units, indent="  "):
    rows = _rows(units)
    if not rows:
        return indent + "(none)"
    w = [max(len(HDRS[i]), *(len(r[i]) for r in rows)) for i in range(5)]
    out = [indent + "  ".join(HDRS[i].ljust(w[i]) for i in range(5)),
           indent + "  ".join("-" * w[i] for i in range(5))]
    for r in rows:
        out.append(indent + "  ".join(r[i].ljust(w[i]) for i in range(5)))
    return "\n".join(out)


def _html_table(units, highlight=False):
    if not units:
        return '<p style="color:#666;margin:4px 0 16px">None available.</p>'
    th = ("padding:7px 12px;text-align:left;font:600 12px/1.4 -apple-system,"
          "Helvetica,Arial,sans-serif;color:#555;border-bottom:2px solid #ddd;"
          "text-transform:uppercase;letter-spacing:.04em")
    td = ("padding:9px 12px;font:14px/1.4 -apple-system,Helvetica,Arial,"
          "sans-serif;color:#111;border-bottom:1px solid #eee")
    h = ['<table cellspacing="0" cellpadding="0" style="border-collapse:collapse;'
         'margin:4px 0 18px;min-width:420px"><tr>']
    for x in HDRS:
        h.append('<th style="%s">%s</th>' % (th, x))
    h.append("</tr>")
    for r in _rows(units):
        bg = ';background:#fff8e1' if highlight else ''
        h.append("<tr>")
        for i, cell in enumerate(r):
            strong = ';font-weight:600' if i in (0, 2) else ''
            h.append('<td style="%s%s%s">%s</td>' % (td, bg, strong, cell))
        h.append("</tr>")
    h.append("</table>")
    return "".join(h)


def build_report(units, threshold, include_podium_08, state, no_state):
    t08 = [u for u in units if u["tower_08"]]

    # Price-alert candidates: the 1508 line, or any 2BR+ priced like a glitch.
    cands = []
    for u in units:
        if u["min_rent"] is None or u["min_rent"] > threshold:
            continue
        if u["tower_08"]:
            cands.append(u)
        elif (u["beds"] or 0) >= 2:
            cands.append(u)
        elif include_podium_08 and u["ends_08"]:
            cands.append(u)

    fresh = []
    for u in cands:
        key = "%s@%s" % (u["unit"], u["min_rent"])
        if no_state or key not in state.get("alerted", {}):
            fresh.append((u, key))
    fresh.sort(key=lambda x: x[0]["min_rent"])

    now = dt.datetime.now().strftime("%a %b %-d, %-I:%M %p")
    alert = bool(fresh)
    hit_units = [u for u, _ in fresh]
    other = [u for u in hit_units if not u["tower_08"]]

    # ---------------------------------------------------------------- subject
    if alert:
        top = hit_units[0]
        subject = "West Edge %s — %s — BOOK NOW" % (top["unit"], money(top["min_rent"]))
    elif t08:
        cheapest = min(u["min_rent"] for u in t08 if u["min_rent"] is not None)
        subject = "West Edge: %d T08 available, from %s" % (len(t08), money(cheapest))
    else:
        subject = "West Edge: no T08 available"

    # ------------------------------------------------------------- plain text
    b = []
    if alert:
        b += ["*** UNDER %s — ACT NOW ***" % money(threshold), "",
              _text_table(hit_units), "", "Book: " + PROPERTY_URL, "",
              "=" * 50, ""]
    b += ["West Edge — T08 line (2BR/2BA, 1,362 sf)",
          "Same stack as 1508.   %s" % now, "",
          _text_table(t08), ""]
    if other:
        b += ["Also under %s (not T08):" % money(threshold), "",
              _text_table(other), ""]
    if not alert:
        b.append("Nothing at or under %s." % money(threshold))
    b += ["", PROPERTY_URL]
    body = "\n".join(b)

    # -------------------------------------------------------------------- html
    wrap = ('font:14px/1.5 -apple-system,BlinkMacSystemFont,Helvetica,Arial,'
            'sans-serif;color:#111;max-width:620px')
    h = ['<div style="%s">' % wrap]
    if alert:
        h.append(
            '<div style="background:#b3261e;color:#fff;padding:14px 16px;'
            'border-radius:6px;margin-bottom:18px">'
            '<div style="font:700 17px/1.3 inherit">Under %s — act now</div>'
            '<div style="font-size:13px;opacity:.9;margin-top:3px">%d unit%s'
            '</div></div>' % (money(threshold), len(hit_units),
                              "" if len(hit_units) == 1 else "s"))
        h.append(_html_table(hit_units, highlight=True))
        h.append('<p style="margin:0 0 24px"><a href="%s" style="background:#1a73e8;'
                 'color:#fff;text-decoration:none;padding:11px 20px;border-radius:5px;'
                 'font-weight:600;display:inline-block">Book now</a></p>'
                 '<hr style="border:0;border-top:1px solid #ddd;margin:24px 0">'
                 % PROPERTY_URL)

    h.append('<div style="font:600 16px/1.3 inherit;margin-bottom:2px">'
             'T08 line &middot; 2BR/2BA &middot; 1,362 sf</div>'
             '<div style="color:#666;font-size:13px;margin-bottom:10px">'
             'Same stack as 1508 &middot; %s</div>' % now)
    h.append(_html_table(t08))

    if other:
        h.append('<div style="font:600 15px/1.3 inherit;margin:18px 0 2px">'
                 'Also under %s (not T08)</div>' % money(threshold))
        h.append(_html_table(other))

    if not alert:
        h.append('<p style="color:#666;font-size:13px;margin:0 0 18px">'
                 'Nothing at or under %s.</p>' % money(threshold))

    h.append('<p style="font-size:12px;color:#888;margin-top:22px">'
             '<a href="%s" style="color:#888">Greystar listing</a> &middot; '
             '%d units listed overall</p></div>' % (URL, len(units)))
    html = "".join(h)

    return {
        "alert": alert,
        "subject": subject,
        "body": body,
        "html": html,
        "fresh_keys": [k for _, k in fresh],
        "threshold": threshold,
        "units": units,
        "eights": [u for u in units if u["ends_08"]],
        "t08": t08,
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
    }
# --------------------------------------------------------------------- driver

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    ap.add_argument("--include-podium-08", action="store_true",
                    help="also price-alert on 1BR podium units ending in 08")
    ap.add_argument("--no-state", action="store_true",
                    help="ignore the de-dup state file (always alert)")
    ap.add_argument("--commit", action="store_true",
                    help="record this run's alerts so they don't repeat")
    ap.add_argument("--text", action="store_true", help="print the email body, not JSON")
    ap.add_argument("--html-file", help="parse a saved HTML file instead of fetching")
    ap.add_argument("--state-file", default=None,
                    help="where to keep alert de-dup state (default $WEST_EDGE_STATE)")
    args = ap.parse_args()

    state = load_state(args.state_file)
    try:
        html = open(args.html_file, encoding="utf-8", errors="replace").read() \
            if args.html_file else fetch()
        units, fps = parse(html)
        if not units:
            raise RuntimeError("parsed 0 units — page layout may have changed")
        units = enrich(units, fps)
    except Exception as e:
        rep = {
            "alert": False,
            "error": "%s: %s" % (type(e).__name__, e),
            "subject": "West Edge watcher: check FAILED",
            "body": "Could not read availability.\n\n%s: %s\n\nCheck manually: %s"
                    % (type(e).__name__, e, URL),
            "units": [],
            "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        }
        print(args.text and rep["body"] or json.dumps(rep, indent=2))
        return 2

    rep = build_report(units, args.threshold, args.include_podium_08, state, args.no_state)

    if args.commit and rep["fresh_keys"]:
        for k in rep["fresh_keys"]:
            state.setdefault("alerted", {})[k] = rep["checked_at"]
        state["last_run"] = rep["checked_at"]
        save_state(state, args.state_file)
    elif args.commit:
        state["last_run"] = rep["checked_at"]
        save_state(state, args.state_file)

    print(rep["body"] if args.text else json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
