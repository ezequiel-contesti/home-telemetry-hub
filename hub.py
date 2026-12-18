#!/usr/bin/env python3
"""Home Telemetry Hub.

Collects telemetry from smart-home device APIs, normalizes every reading
into one common format, keeps an append-only history, and renders a single
dashboard with alerts.

Sources:
  - Samsung SmartThings (fridges, washers, ovens, air conditioners, ...)
    via the public SmartThings API, using a personal access token.
  - Open-Meteo (outdoor temperature and humidity). No API key needed.
  - A built-in simulator, so the hub runs out of the box with demo data.

Standard library only. No installation step: clone and run.

Examples:
  python3 hub.py --demo                 Poll simulated devices once
  python3 hub.py --once                 Poll the real APIs once
  python3 hub.py --interval 300         Keep polling every 5 minutes
  python3 hub.py --html report.html     Build the dashboard from history
  python3 hub.py --json                 Print the latest state as JSON

Exit code is 1 when any warning alert is active, 0 otherwise.
"""

import argparse
import html
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

SMARTTHINGS_BASE = "https://api.smartthings.com/v1"
OPEN_METEO_BASE = "https://api.open-meteo.com/v1/forecast"
DEFAULT_HISTORY = "history.jsonl"
STALE_AFTER_MINUTES = 30
FRIDGE_MAX_C = 5.0
FREEZER_MAX_C = -15.0


def utcnow():
    return datetime.now(timezone.utc)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)


def reading(device, source, metric, value, unit, when=None):
    """One normalized telemetry reading, whatever API it came from."""
    return {
        "device": device,
        "source": source,
        "metric": metric,
        "value": value,
        "unit": unit,
        "timestamp": iso(when or utcnow()),
    }


# ---------------------------------------------------------------------------
# Connectors. Each returns a list of normalized readings.
# ---------------------------------------------------------------------------

def fetch_json(url, headers=None, timeout=15):
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


# SmartThings capability -> (metric, unit). Only the capabilities that make
# sense as home telemetry are mapped; everything else is ignored.
SMARTTHINGS_CAPABILITIES = {
    ("temperatureMeasurement", "temperature"): ("temperature", "°C"),
    ("relativeHumidityMeasurement", "humidity"): ("humidity", "%"),
    ("switch", "switch"): ("power_state", ""),
    ("washerOperatingState", "machineState"): ("machine_state", ""),
    ("dryerOperatingState", "machineState"): ("machine_state", ""),
    ("ovenOperatingState", "machineState"): ("machine_state", ""),
    ("thermostatCoolingSetpoint", "coolingSetpoint"): ("setpoint", "°C"),
    ("thermostatHeatingSetpoint", "heatingSetpoint"): ("setpoint", "°C"),
    ("powerMeter", "power"): ("power", "W"),
    ("energyMeter", "energy"): ("energy", "kWh"),
    ("battery", "battery"): ("battery", "%"),
}


def normalize_smartthings_status(device_name, status, when=None):
    """Turn one SmartThings device status payload into readings.

    Appliances expose extra components (a fridge has "cooler" and
    "freezer"), so every component is walked and named in the device
    label when it is not the main one.
    """
    readings = []
    for component, capabilities in status.get("components", {}).items():
        label = device_name
        if component != "main":
            label = "%s (%s)" % (device_name, component)
        for capability, attributes in capabilities.items():
            for attribute, payload in attributes.items():
                mapped = SMARTTHINGS_CAPABILITIES.get((capability, attribute))
                if not mapped or not isinstance(payload, dict):
                    continue
                value = payload.get("value")
                if value is None:
                    continue
                metric, unit = mapped
                readings.append(reading(label, "smartthings", metric,
                                        value, unit, when))
    return readings


def poll_smartthings(token):
    headers = {"Authorization": "Bearer " + token}
    listing = fetch_json(SMARTTHINGS_BASE + "/devices", headers)
    readings = []
    for device in listing.get("items", []):
        name = device.get("label") or device.get("name") or device["deviceId"]
        status = fetch_json(
            "%s/devices/%s/status" % (SMARTTHINGS_BASE, device["deviceId"]),
            headers)
        readings.extend(normalize_smartthings_status(name, status))
    return readings


def normalize_open_meteo(payload, when=None):
    current = payload.get("current", {})
    readings = []
    if current.get("temperature_2m") is not None:
        readings.append(reading("Outdoor", "open-meteo", "temperature",
                                current["temperature_2m"], "°C", when))
    if current.get("relative_humidity_2m") is not None:
        readings.append(reading("Outdoor", "open-meteo", "humidity",
                                current["relative_humidity_2m"], "%", when))
    return readings


def poll_open_meteo(latitude, longitude):
    url = ("%s?latitude=%s&longitude=%s"
           "&current=temperature_2m,relative_humidity_2m"
           % (OPEN_METEO_BASE, latitude, longitude))
    return normalize_open_meteo(fetch_json(url))


def poll_simulator(when=None):
    """Demo devices with plausible values, so the hub runs with no setup.

    Values drift with the time of day the way real appliances do: the
    fridge warms up a little in the afternoon, the AC works harder when
    it is hot outside.
    """
    when = when or utcnow()
    hour = when.hour + when.minute / 60.0
    fridge = 3.6 + 0.7 * math.sin((hour - 9) / 24 * 2 * math.pi)
    freezer = -18.5 + 0.8 * math.sin((hour - 6) / 24 * 2 * math.pi)
    outdoor = 9.0 + 5.0 * math.sin((hour - 9) / 24 * 2 * math.pi)
    indoor = 21.5 + 0.6 * math.sin((hour - 12) / 24 * 2 * math.pi)
    return [
        reading("Kitchen Fridge (cooler)", "simulator", "temperature",
                round(fridge, 1), "°C", when),
        reading("Kitchen Fridge (freezer)", "simulator", "temperature",
                round(freezer, 1), "°C", when),
        reading("Washing Machine", "simulator", "machine_state",
                "run", "", when),
        reading("Washing Machine", "simulator", "power", 420, "W", when),
        reading("Living Room AC", "simulator", "temperature",
                round(indoor, 1), "°C", when),
        reading("Living Room AC", "simulator", "setpoint", 22, "°C", when),
        reading("Living Room AC", "simulator", "power_state", "on", "", when),
        reading("Oven", "simulator", "machine_state", "ready", "", when),
        reading("Outdoor", "simulator", "temperature",
                round(outdoor, 1), "°C", when),
        reading("Outdoor", "simulator", "humidity", 68, "%", when),
    ]


# ---------------------------------------------------------------------------
# History: append-only JSONL, one reading per line.
# ---------------------------------------------------------------------------

def append_history(path, readings):
    with open(path, "a", encoding="utf-8") as handle:
        for item in readings:
            handle.write(json.dumps(item) + "\n")


def load_history(path):
    if not os.path.exists(path):
        return []
    readings = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                readings.append(json.loads(line))
    readings.sort(key=lambda item: item["timestamp"])
    return readings


def latest_state(readings):
    """Most recent reading per (device, metric)."""
    latest = {}
    for item in readings:
        latest[(item["device"], item["metric"])] = item
    return latest


def series(readings, device, metric):
    return [item for item in readings
            if item["device"] == device and item["metric"] == metric
            and isinstance(item["value"], (int, float))]


# ---------------------------------------------------------------------------
# Alerts: the checks a support engineer would run on this data.
# ---------------------------------------------------------------------------

def evaluate_alerts(readings, now=None):
    now = now or utcnow()
    latest = latest_state(readings)
    alerts = []

    def add(severity, device, message):
        alerts.append({"severity": severity, "device": device,
                       "message": message})

    for (device, metric), item in sorted(latest.items()):
        value = item["value"]
        if metric == "temperature" and isinstance(value, (int, float)):
            if "freezer" in device.lower() and value > FREEZER_MAX_C:
                add("warning", device,
                    "Freezer is at %.1f °C, above the %.0f °C safe limit. "
                    "Check the door seal and that vents are not blocked."
                    % (value, FREEZER_MAX_C))
            elif "fridge" in device.lower() and value > FRIDGE_MAX_C:
                add("warning", device,
                    "Fridge is at %.1f °C, above the %.0f °C food-safety "
                    "limit. Check whether the door was left open."
                    % (value, FRIDGE_MAX_C))
        if metric == "machine_state" and value == "finished":
            add("info", device,
                "Cycle finished. Ready to unload before laundry sits "
                "damp in the drum.")

    last_seen = {}
    for item in readings:
        seen = parse_iso(item["timestamp"])
        if item["device"] not in last_seen or seen > last_seen[item["device"]]:
            last_seen[item["device"]] = seen
    for device, seen in sorted(last_seen.items()):
        age = (now - seen).total_seconds() / 60.0
        if age > STALE_AFTER_MINUTES:
            add("warning", device,
                "Stopped reporting %d minutes ago. Last reading %s. "
                "Check power and Wi-Fi before trusting its last values."
                % (age, iso(seen)))

    indoor = latest.get(("Living Room AC", "temperature"))
    outdoor = latest.get(("Outdoor", "temperature"))
    ac_state = latest.get(("Living Room AC", "power_state"))
    if indoor and outdoor and ac_state and ac_state["value"] == "on":
        if outdoor["value"] < indoor["value"] - 3:
            add("info", "Living Room AC",
                "It is %.1f °C outside and %.1f °C inside, and the AC is "
                "running. Opening windows would cool the room for free."
                % (outdoor["value"], indoor["value"]))

    alerts.sort(key=lambda alert: (alert["severity"] != "warning",
                                   alert["device"]))
    return alerts


# ---------------------------------------------------------------------------
# Dashboard: one self-contained HTML file, no JavaScript, no external
# resources, so it can be shared as-is.
# ---------------------------------------------------------------------------

def sparkline(points, width=220, height=44):
    if len(points) < 2:
        return ""
    values = [point["value"] for point in points]
    low, high = min(values), max(values)
    span = (high - low) or 1
    step = width / (len(values) - 1)
    coords = " ".join(
        "%.1f,%.1f" % (index * step,
                       height - 4 - (value - low) / span * (height - 8))
        for index, value in enumerate(values))
    return ('<svg width="%d" height="%d" viewBox="0 0 %d %d">'
            '<polyline points="%s" fill="none" stroke="#2563eb" '
            'stroke-width="2"/></svg>' % (width, height, width, height,
                                          coords))


def format_value(item):
    value = item["value"]
    if isinstance(value, float):
        text = "%.1f" % value
    else:
        text = str(value)
    return text + (" " + item["unit"] if item["unit"] else "")


def render_dashboard(readings, alerts, generated=None):
    generated = generated or utcnow()
    latest = latest_state(readings)
    devices = sorted({device for device, _ in latest})
    sources = sorted({item["source"] for item in readings})
    warnings = sum(1 for alert in alerts if alert["severity"] == "warning")
    today = iso(generated)[:10]
    readings_today = sum(1 for item in readings
                         if item["timestamp"].startswith(today))

    cards = []
    for device in devices:
        rows = []
        trend = ""
        for (name, metric), item in sorted(latest.items()):
            if name != device:
                continue
            rows.append(
                '<div class="metric"><span class="metric-name">%s</span>'
                '<span class="metric-value">%s</span></div>'
                % (html.escape(metric.replace("_", " ")),
                   html.escape(format_value(item))))
            if metric == "temperature":
                trend = sparkline(series(readings, device, metric)[-48:])
        source = next(item["source"] for (name, _), item in latest.items()
                      if name == device)
        cards.append(
            '<div class="card"><h3>%s</h3><div class="source">%s</div>%s%s'
            '</div>' % (html.escape(device), html.escape(source),
                        "".join(rows), trend))

    if alerts:
        alert_rows = "".join(
            '<div class="alert %s"><strong>%s</strong> %s</div>'
            % (alert["severity"], html.escape(alert["device"]),
               html.escape(alert["message"]))
            for alert in alerts)
    else:
        alert_rows = ('<div class="alert ok">All devices reporting '
                      'normally. Nothing needs attention.</div>')

    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Home Telemetry Hub</title>
<style>
body { font-family: -apple-system, "Segoe UI", Roboto, sans-serif;
       background: #0f172a; color: #e2e8f0; margin: 0; padding: 32px; }
h1 { margin: 0 0 4px; font-size: 28px; }
.sub { color: #94a3b8; margin-bottom: 24px; }
.stats { display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 24px; }
.stat { background: linear-gradient(135deg, #1d4ed8, #0ea5e9);
        border-radius: 12px; padding: 16px 20px; min-width: 140px; }
.stat .num { font-size: 30px; font-weight: 700; }
.stat .label { color: #dbeafe; font-size: 13px; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
        gap: 16px; }
.card { background: #1e293b; border-radius: 12px; padding: 16px 20px; }
.card h3 { margin: 0 0 2px; font-size: 17px; }
.source { color: #64748b; font-size: 12px; margin-bottom: 10px;
          text-transform: uppercase; letter-spacing: 0.05em; }
.metric { display: flex; justify-content: space-between; padding: 3px 0; }
.metric-name { color: #94a3b8; text-transform: capitalize; }
.metric-value { font-weight: 600; }
.alerts { margin-top: 24px; background: #1e293b; border-radius: 12px;
          padding: 16px 20px; }
.alerts h2 { margin: 0 0 12px; font-size: 19px; }
.alert { padding: 10px 14px; border-radius: 8px; margin-bottom: 8px;
         background: #0f172a; }
.alert.warning { border-left: 4px solid #f59e0b; }
.alert.info { border-left: 4px solid #0ea5e9; }
.alert.ok { border-left: 4px solid #22c55e; }
</style>
</head>
<body>
<h1>Home Telemetry Hub</h1>
<div class="sub">All your smart appliances in one place. Updated %s.</div>
<div class="stats">
<div class="stat"><div class="num">%d</div><div class="label">Devices</div></div>
<div class="stat"><div class="num">%d</div><div class="label">Readings today</div></div>
<div class="stat"><div class="num">%d</div><div class="label">Active warnings</div></div>
<div class="stat"><div class="num">%d</div><div class="label">Sources</div></div>
</div>
<div class="grid">%s</div>
<div class="alerts"><h2>What needs attention</h2>%s</div>
</body>
</html>
""" % (iso(generated), len(devices), readings_today, warnings,
       len(sources), "".join(cards), alert_rows)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------

def poll_real_sources(latitude, longitude):
    readings = []
    token = os.environ.get("SMARTTHINGS_TOKEN")
    if token:
        try:
            readings.extend(poll_smartthings(token))
        except urllib.error.HTTPError as error:
            if error.code == 401:
                print("SmartThings rejected the token. Personal access "
                      "tokens expire 24 hours after creation; generate a "
                      "new one at account.smartthings.com/tokens.",
                      file=sys.stderr)
            else:
                print("SmartThings request failed: HTTP %d" % error.code,
                      file=sys.stderr)
        except urllib.error.URLError as error:
            print("SmartThings unreachable: %s" % error.reason,
                  file=sys.stderr)
    else:
        print("SMARTTHINGS_TOKEN not set, skipping SmartThings. "
              "Use --demo for simulated devices.", file=sys.stderr)
    try:
        readings.extend(poll_open_meteo(latitude, longitude))
    except (urllib.error.URLError, ValueError) as error:
        print("Open-Meteo unreachable: %s" % error, file=sys.stderr)
    return readings


def print_summary(readings, alerts):
    latest = latest_state(readings)
    print("Latest state (%d devices):"
          % len({device for device, _ in latest}))
    for (device, metric), item in sorted(latest.items()):
        print("  %-28s %-14s %s" % (device, metric, format_value(item)))
    if alerts:
        print("\nAlerts:")
        for alert in alerts:
            print("  [%s] %s: %s" % (alert["severity"].upper(),
                                      alert["device"], alert["message"]))
    else:
        print("\nNo alerts. All devices reporting normally.")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Home Telemetry Hub: smart-appliance telemetry from "
                    "multiple APIs in one dashboard.")
    parser.add_argument("--demo", action="store_true",
                        help="poll simulated devices once")
    parser.add_argument("--once", action="store_true",
                        help="poll the real APIs once")
    parser.add_argument("--interval", type=int, metavar="SECONDS",
                        help="keep polling the real APIs every N seconds")
    parser.add_argument("--html", metavar="FILE",
                        help="write the dashboard HTML to FILE")
    parser.add_argument("--json", action="store_true",
                        help="print latest state and alerts as JSON")
    parser.add_argument("--history", default=DEFAULT_HISTORY,
                        help="history file (default: %(default)s)")
    parser.add_argument("--latitude", type=float, default=49.28,
                        help="latitude for outdoor weather (default: "
                             "Vancouver)")
    parser.add_argument("--longitude", type=float, default=-123.12,
                        help="longitude for outdoor weather")
    args = parser.parse_args(argv)

    if not (args.demo or args.once or args.interval or args.html
            or args.json):
        parser.print_help()
        return 2

    while True:
        if args.demo:
            fresh = poll_simulator()
        elif args.once or args.interval:
            fresh = poll_real_sources(args.latitude, args.longitude)
        else:
            fresh = []
        if fresh:
            append_history(args.history, fresh)

        readings = load_history(args.history)
        alerts = evaluate_alerts(readings)

        if args.json:
            print(json.dumps({
                "latest": [latest_state(readings)[key]
                           for key in sorted(latest_state(readings))],
                "alerts": alerts,
            }, indent=2))
        elif not args.interval:
            print_summary(readings, alerts)

        if args.html:
            with open(args.html, "w", encoding="utf-8") as handle:
                handle.write(render_dashboard(readings, alerts))
            print("Dashboard written to %s" % args.html)

        if not args.interval:
            break
        print("Polled %d readings at %s. Next poll in %ds."
              % (len(fresh), iso(utcnow()), args.interval))
        time.sleep(args.interval)

    return 1 if any(alert["severity"] == "warning" for alert in alerts) else 0


if __name__ == "__main__":
    sys.exit(main())
