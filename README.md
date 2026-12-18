# Home Telemetry Hub

Smart appliances each come with their own app. The fridge reports to one place, the washer to another, the air conditioner to a third. This hub polls those APIs, normalizes every reading into one common format, keeps the history, and renders a single dashboard with alerts.

A Python tool (standard library only) that integrates telemetry from different device APIs into one place:

- **Samsung SmartThings** for appliances (fridge, freezer, washer, oven, air conditioner) through the public SmartThings API
- **Open-Meteo** for outdoor temperature and humidity, no API key needed
- **A built-in simulator**, so it runs out of the box with demo data and no hardware

Demo video (90 s): https://youtu.be/YFkezVKCZiE

## Quick start

No installation step. Clone and run:

```bash
python3 hub.py --demo
python3 hub.py --html report.html
```

Open `report.html` in a browser. The dashboard is a single self-contained file with no JavaScript and no external resources, so it can be shared as-is.

![Dashboard](sample_report.png)

The sample above ships with the repo: `sample_history.jsonl` holds 24 hours of readings with a story in it (a fridge door left open in the afternoon, an oven that stopped reporting, a washer finishing its cycle), and `sample_report.html` is the dashboard generated from it.

## Connecting real devices

For Samsung appliances, generate a personal access token at [account.smartthings.com/tokens](https://account.smartthings.com/tokens) with device read permissions, then:

```bash
export SMARTTHINGS_TOKEN=your-token
python3 hub.py --once
python3 hub.py --interval 300 --html report.html
```

One honest limitation: since late 2024, SmartThings personal access tokens expire 24 hours after creation. The hub detects the expired token and tells you to generate a new one instead of failing silently. For permanent access, SmartThings expects a full OAuth app registration, which is out of scope for a tool this size.

Outdoor weather works with no token at all. Coordinates default to Vancouver and can be changed with `--latitude` and `--longitude`.

## How it works

Every source returns readings in one normalized shape, whatever the vendor API looks like:

```json
{"device": "Kitchen Fridge (cooler)", "source": "smartthings",
 "metric": "temperature", "value": 3.8, "unit": "°C",
 "timestamp": "2026-12-18T21:34:20Z"}
```

SmartThings appliances expose components (a fridge has a cooler and a freezer), so the connector walks every component and capability and maps the ones that make sense as telemetry: temperature, humidity, machine state, setpoints, power, energy, battery.

Readings are appended to `history.jsonl`, an append-only file with one reading per line. The dashboard reads the history back to show trends next to the latest values, not just a snapshot.

## Alerts

The checks a support engineer would run on this data:

- Fridge above 5 °C or freezer above -15 °C (food-safety limits)
- A device that stopped reporting for more than 30 minutes, so its last values are not trusted blindly
- Washer or dryer cycle finished
- Air conditioner running while it is much colder outside, when open windows would cool the room for free

Exit code is 1 when any warning alert is active and 0 otherwise, so the hub drops into a cron job or a monitoring check without extra glue.

## Usage

```
python3 hub.py --demo                  Poll simulated devices once
python3 hub.py --once                  Poll the real APIs once
python3 hub.py --interval 300          Keep polling every 5 minutes
python3 hub.py --html report.html      Build the dashboard from history
python3 hub.py --json                  Print latest state and alerts as JSON
python3 hub.py --history FILE          Use a different history file
```

## Tests

```bash
python3 -m unittest discover -s tests
```

16 tests cover SmartThings and Open-Meteo normalization, the alert rules, history storage, dashboard rendering, and the CLI.

## License

MIT
