"""Capture full-page screenshots of the app in successive interaction states for the trailer.

For each state, headless Chrome renders the app with preferences applied, saves a PNG, and
records the page coordinates of the controls the trailer's cursor clicks.
Usage: python trailer/capture_app.py APP_HTML OUT_DIR
"""
import json
import os
import re
import subprocess
import sys

APP, OUT = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
W, H = 1500, 2600
os.makedirs(OUT, exist_ok=True)

# Each state adds one action to the previous ones.
ACTIONS = [
    None,
    ("radio", "vibe_workload", "moderate"),
    ("radio", "midterm", "no"),
    ("radio", "final", "no"),
    ("radio", "project", "yes"),
    ("flag", None, None),
]
TARGETS = {
    "workload": 'input[name=vibe_workload][value=moderate] + span',
    "midterm": 'input[name=midterm][value=no] + span',
    "final": 'input[name=final][value=no] + span',
    "project": 'input[name=project][value=yes] + span',
    "results": '#results',
    "card0": '.card',
    "flagcard": '.card:has(.bg-flag)',
    "flag": '.bg-flag summary',
}

src = open(APP, encoding="utf-8").read()
meta = {"width": W, "states": []}
for i in range(len(ACTIONS)):
    js = ["var f=document.getElementById('preferences');"]
    for act in ACTIONS[1: i + 1]:
        kind, name, val = act
        if kind == "radio":
            js.append(f"document.querySelector('input[name={name}][value={val}]').checked=true;")
    js.append("f.dispatchEvent(new Event('change'));")
    if ACTIONS[i] and ACTIONS[i][0] == "flag":
        js.append("document.querySelector('.bg-flag').open=true;")
    js.append("var T=%s, R={};" % json.dumps(TARGETS))
    js.append("for (var k in T){var e=document.querySelector(T[k]); if(e){var b=e.getBoundingClientRect();"
              "R[k]=[b.left+scrollX,b.top+scrollY,b.width,b.height];}}")
    js.append("R.docH=document.documentElement.scrollHeight;")
    js.append("var p=document.createElement('pre');p.id='capture-out';p.style.display='none';"
              "p.textContent=JSON.stringify(R);document.body.appendChild(p);")
    page = os.path.join(OUT, f"state{i}.html")
    open(page, "w", encoding="utf-8").write(src.replace("</body>", "<script>" + "".join(js) + "</script></body>"))
    png = os.path.join(OUT, f"state{i}.png")
    common = [CHROME, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--window-size={W},{H}",
              "--force-device-scale-factor=1"]
    subprocess.run(common + [f"--screenshot={png}", "file://" + page], check=True, capture_output=True)
    dom = subprocess.run(common + ["--dump-dom", "file://" + page], check=True, capture_output=True, text=True).stdout
    rects = json.loads(re.search(r'<pre id="capture-out"[^>]*>(.*?)</pre>', dom, re.S).group(1).replace("&quot;", '"'))
    meta["states"].append({"png": os.path.basename(png), "rects": rects})
    os.remove(page)
json.dump(meta, open(os.path.join(OUT, "states.json"), "w"), indent=1)
print(json.dumps(meta["states"][-1]["rects"]), meta["states"][0]["rects"]["docH"])
