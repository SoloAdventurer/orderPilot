"""Render reports/OrderPilot_Final_Report.md to HTML and PDF (pandoc + headless Chrome; Mermaid for diagrams).

    python reports/build_report.py      # or: make report
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "OrderPilot_Final_Report.md"
HTML = HERE / "OrderPilot_Final_Report.html"
PDF = HERE / "OrderPilot_Final_Report.pdf"
MERMAID = ('<script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script>\n'
           '<script>mermaid.initialize({startOnLoad: true, theme: "neutral", flowchart: {useMaxWidth: true}});</script>')
BROWSERS = [os.getenv("CHROME", ""), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", "google-chrome", "chromium",
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]


def main() -> None:
    header = HERE / ".mermaid-header.html"
    header.write_text(MERMAID, encoding="utf-8")
    try:
        subprocess.run(["pandoc", str(SRC), "--standalone", "--from", "markdown+raw_html", "--to", "html5",
                        "--css", "report.css", "--embed-resources", "--include-in-header", str(header),
                        "--resource-path", f"{HERE}{os.pathsep}{HERE.parent}", "--output", str(HTML)],
                       check=True, cwd=HERE)
    finally:
        header.unlink(missing_ok=True)
    # pandoc emits <pre class="mermaid"><code>...</code></pre>; Mermaid would parse the <code> tag as diagram text
    html = HTML.read_text(encoding="utf-8")
    html = re.sub(r'<pre class="mermaid"><code>(.*?)</code></pre>', r'<pre class="mermaid">\1</pre>', html, flags=re.S)
    HTML.write_text(html, encoding="utf-8")
    browser = next((b for b in BROWSERS if b and (Path(b).exists() or shutil.which(b))), None)
    if browser is None:
        raise SystemExit(f"wrote {HTML.name}; no Chrome/Edge found for the PDF (set CHROME=/path/to/chrome)")
    subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--virtual-time-budget=20000", f"--print-to-pdf={PDF}", HTML.as_uri()],
                   check=True, capture_output=True, timeout=180)
    print(f"wrote {HTML.relative_to(HERE.parent)} and {PDF.relative_to(HERE.parent)}")


if __name__ == "__main__":
    main()
