import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import hub


def at(minutes_ago):
    return hub.utcnow() - timedelta(minutes=minutes_ago)


class SmartThingsNormalizationTest(unittest.TestCase):
    def test_fridge_components_become_separate_devices(self):
        status = {"components": {
            "cooler": {"temperatureMeasurement": {
                "temperature": {"value": 3.8, "unit": "C"}}},
            "freezer": {"temperatureMeasurement": {
                "temperature": {"value": -18.2, "unit": "C"}}},
            "main": {"switch": {"switch": {"value": "on"}}},
        }}
        readings = hub.normalize_smartthings_status("Kitchen Fridge", status)
        by_device = {item["device"]: item for item in readings}
        self.assertEqual(by_device["Kitchen Fridge (cooler)"]["value"], 3.8)
        self.assertEqual(by_device["Kitchen Fridge (freezer)"]["value"], -18.2)
        self.assertEqual(by_device["Kitchen Fridge"]["metric"], "power_state")

    def test_unknown_capabilities_and_null_values_are_ignored(self):
        status = {"components": {"main": {
            "customCapability": {"thing": {"value": 1}},
            "temperatureMeasurement": {"temperature": {"value": None}},
        }}}
        self.assertEqual(
            hub.normalize_smartthings_status("Sensor", status), [])


class OpenMeteoNormalizationTest(unittest.TestCase):
    def test_current_weather_becomes_outdoor_readings(self):
        payload = {"current": {"temperature_2m": 8.4,
                               "relative_humidity_2m": 71}}
        readings = hub.normalize_open_meteo(payload)
        self.assertEqual(len(readings), 2)
        self.assertEqual(readings[0]["device"], "Outdoor")
        self.assertEqual(readings[0]["value"], 8.4)


class AlertsTest(unittest.TestCase):
    def test_hot_fridge_warns(self):
        readings = [hub.reading("Kitchen Fridge (cooler)", "smartthings",
                                "temperature", 7.1, "°C")]
        alerts = hub.evaluate_alerts(readings)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["severity"], "warning")
        self.assertIn("food-safety", alerts[0]["message"])

    def test_warm_freezer_warns(self):
        readings = [hub.reading("Kitchen Fridge (freezer)", "smartthings",
                                "temperature", -9.0, "°C")]
        alerts = hub.evaluate_alerts(readings)
        self.assertEqual(alerts[0]["severity"], "warning")

    def test_normal_fridge_is_quiet(self):
        readings = [hub.reading("Kitchen Fridge (cooler)", "smartthings",
                                "temperature", 3.9, "°C")]
        self.assertEqual(hub.evaluate_alerts(readings), [])

    def test_stale_device_warns(self):
        readings = [hub.reading("Oven", "smartthings", "machine_state",
                                "ready", "", at(90))]
        alerts = hub.evaluate_alerts(readings)
        self.assertEqual(len(alerts), 1)
        self.assertIn("Stopped reporting", alerts[0]["message"])

    def test_finished_washer_is_info(self):
        readings = [hub.reading("Washing Machine", "smartthings",
                                "machine_state", "finished", "")]
        alerts = hub.evaluate_alerts(readings)
        self.assertEqual(alerts[0]["severity"], "info")

    def test_free_cooling_tip(self):
        readings = [
            hub.reading("Living Room AC", "smartthings", "temperature",
                        23.0, "°C"),
            hub.reading("Living Room AC", "smartthings", "power_state",
                        "on", ""),
            hub.reading("Outdoor", "open-meteo", "temperature", 11.0, "°C"),
        ]
        alerts = hub.evaluate_alerts(readings)
        self.assertEqual(len(alerts), 1)
        self.assertIn("for free", alerts[0]["message"])


class HistoryTest(unittest.TestCase):
    def test_append_and_load_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "history.jsonl")
            hub.append_history(path, hub.poll_simulator())
            hub.append_history(path, hub.poll_simulator())
            readings = hub.load_history(path)
            self.assertEqual(len(readings), 20)
            self.assertEqual(readings[0]["source"], "simulator")

    def test_missing_history_loads_empty(self):
        self.assertEqual(hub.load_history("/nonexistent/history.jsonl"), [])


class DashboardTest(unittest.TestCase):
    def test_dashboard_shows_devices_alerts_and_trend(self):
        readings = []
        for minutes in (60, 30, 0):
            readings.append(hub.reading(
                "Kitchen Fridge (cooler)", "smartthings", "temperature",
                7.0, "°C", at(minutes)))
        alerts = hub.evaluate_alerts(readings)
        page = hub.render_dashboard(readings, alerts)
        self.assertIn("Home Telemetry Hub", page)
        self.assertIn("Kitchen Fridge (cooler)", page)
        self.assertIn("What needs attention", page)
        self.assertIn("<svg", page)

    def test_dashboard_is_self_contained(self):
        page = hub.render_dashboard(hub.poll_simulator(), [])
        self.assertNotIn("http://", page)
        self.assertNotIn("https://", page)
        self.assertNotIn("<script", page)

    def test_device_names_are_escaped(self):
        readings = [hub.reading("<b>Fridge</b>", "simulator", "temperature",
                                3.0, "°C")]
        page = hub.render_dashboard(readings, [])
        self.assertIn("&lt;b&gt;Fridge&lt;/b&gt;", page)


class CliTest(unittest.TestCase):
    def test_demo_run_exits_zero_without_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "history.jsonl")
            self.assertEqual(hub.main(["--demo", "--history", history]), 0)
            self.assertTrue(os.path.exists(history))

    def test_json_output_parses(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = os.path.join(tmp, "history.jsonl")
            hub.append_history(history, hub.poll_simulator())
            import io
            from contextlib import redirect_stdout
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                hub.main(["--json", "--history", history])
            payload = json.loads(buffer.getvalue())
            self.assertIn("latest", payload)
            self.assertIn("alerts", payload)


if __name__ == "__main__":
    unittest.main()
