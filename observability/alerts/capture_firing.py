"""Save evidence that the Prometheus alerts fire: API snapshots (JSON) and screenshots of Prometheus and Grafana.

Run while the stack is under load (e.g. `make simulate`):

    python -m observability.alerts.capture_firing                 # one snapshot now
    python -m observability.alerts.capture_firing --wait-firing 3 # poll until 3 alerts fire, then snapshot

Writes docs/evaluation/alerts/<UTC timestamp>/{alerts.json, rules.json, *.png}. Screenshots use headless
Chrome or Edge; set CHROME=/path/to/chrome if neither is found.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
PROMETHEUS = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9090")
GRAFANA = os.getenv("GRAFANA_URL", "http://127.0.0.1:3000")
PAGES = {
    "prometheus_alerts.png": f"{PROMETHEUS}/alerts",
    "grafana_alert_rules.png": f"{GRAFANA}/alerting/list?view=list",
    "grafana_dashboard.png": f"{GRAFANA}/d/orderpilot-overview?orgId=1&from=now-30m&to=now&kiosk",
}
BROWSERS = [
    os.getenv("CHROME", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "google-chrome", "chromium", "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]


def _get(path: str) -> dict:
    with urlopen(f"{PROMETHEUS}{path}", timeout=10) as r:
        return json.loads(r.read())


def rule_states() -> dict[str, str]:
    return {r["name"]: r["state"] for g in _get("/api/v1/rules")["data"]["groups"] for r in g["rules"]}


def _browser() -> str | None:
    for b in BROWSERS:
        if b and (Path(b).exists() or shutil.which(b)):
            return b
    return None


def screenshot(browser: str, url: str, out: Path) -> None:
    subprocess.run([browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--window-size=1600,1000",
                    "--virtual-time-budget=15000", f"--screenshot={out}", url],
                   check=True, capture_output=True, timeout=120)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--wait-firing", type=int, default=0, help="poll until this many alerts are firing")
    p.add_argument("--timeout", type=float, default=1800, help="seconds to wait for --wait-firing")
    args = p.parse_args()

    deadline = time.monotonic() + args.timeout
    while True:
        states = rule_states()
        firing = sum(s == "firing" for s in states.values())
        print(f"{datetime.now(timezone.utc):%H:%M:%S} " + ", ".join(f"{n}={s}" for n, s in states.items()), flush=True)
        if firing >= args.wait_firing or time.monotonic() > deadline:
            break
        time.sleep(15)

    out = ROOT / "docs" / "evaluation" / "alerts" / f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    out.mkdir(parents=True)
    (out / "alerts.json").write_text(json.dumps(_get("/api/v1/alerts"), indent=2), encoding="utf-8")
    (out / "rules.json").write_text(json.dumps(_get("/api/v1/rules"), indent=2), encoding="utf-8")
    browser = _browser()
    for name, url in PAGES.items():
        if browser:
            screenshot(browser, url, out / name)
    print(f"{firing}/{len(states)} firing; saved to {out.relative_to(ROOT)}"
          + ("" if browser else " (no Chrome/Edge found: JSON only)"))


if __name__ == "__main__":
    main()
