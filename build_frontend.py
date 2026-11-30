"""Build only public UI assets for Vercel. No provider keys or backend files are copied."""
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parent


def build():
    base = os.environ.get("MEETING_API_BASE", "").strip().rstrip("/")
    url = urlsplit(base)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
        raise ValueError("Set MEETING_API_BASE to the HTTPS backend origin, for example https://your-backend.example.com")
    output = ROOT / "public"
    output.mkdir(exist_ok=True)
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    env.globals["url_for"] = lambda endpoint, filename: "/static/" + filename
    name = os.environ.get("APP_NAME", "ICPAC Minutes").strip() or "ICPAC Minutes"
    first, _, rest = name.partition(" ")
    page = env.get_template("index.html").render(app_name=name, name_first=first, name_rest=rest,
        max_minutes=int(os.environ.get("MAX_RECORDING_MINUTES", "60")),
        ephemeral=os.environ.get("HOSTED_EPHEMERAL") == "1")
    (output / "index.html").write_text(page, encoding="utf-8")
    (output / "runtime-config.js").write_text("window.MEETING_API_BASE = " + json.dumps(base) + ";\n", encoding="utf-8")
    shutil.copytree(ROOT / "static", output / "static", dirs_exist_ok=True)
    return output


if __name__ == "__main__":
    print("Built static frontend:", build())
