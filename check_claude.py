"""Check that Claude can write reports with the key in .env. Costs well under one US cent.

Run from the app folder:  python check_claude.py
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")
sys.stdout.reconfigure(errors="replace")

from claude_writer import ClaudeWriter  # noqa: E402

writer = ClaudeWriter()
if not writer.api_key:
    print("ANTHROPIC_API_KEY is empty. Open .env in this folder, paste your key after ANTHROPIC_API_KEY=, "
          "save, and run this again.")
    sys.exit(1)

provider = os.environ.get("REPORT_PROVIDER", "").strip().lower()
if provider not in ("", "claude", "anthropic"):
    print(f"Note: .env says REPORT_PROVIDER={provider}, so the app will NOT use Claude yet. "
          "Change that line to REPORT_PROVIDER=claude and restart the app.\n")

print(f"Asking {writer.model} (effort {writer.effort}) for a two-line reply...")
try:
    text, used = writer.write([
        {"role": "system", "content": "You are a meeting secretary for ICPAC."},
        {"role": "user", "content": "In one short English sentence and one short Kiswahili sentence, "
                                    "confirm that you are ready to write meeting reports."},
    ])
except RuntimeError as error:
    print(f"FAILED: {error}")
    sys.exit(1)
print(f"OK. {used} answered:\n\n{text}")
