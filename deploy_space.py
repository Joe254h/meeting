"""Put this app on a Hugging Face Space, with a storage bucket to keep its meetings.

Run it on your own computer, in this folder, after signing in to Hugging Face once:

    pip install "huggingface_hub>=1.33,<2"
    hf auth login
    python deploy_space.py

`hf auth login` asks for a token: make a classic token of type "Write" at
huggingface.co/settings/tokens (a fine-grained one may lack the bucket or secret rights).
It stays on your computer. The script then:

  1. creates a private storage bucket, <you>/icpac-minutes-data;
  2. creates a protected Space, <you>/icpac-minutes, with the bucket mounted as the app's
     data folder. Protected means the code is private, while the app opens at
     https://<you>-icpac-minutes.hf.space for anyone who has the team password;
  3. asks for GROQ_API_KEY, ANTHROPIC_API_KEY and APP_PASSWORD (typing is hidden) and saves
     them as Space secrets. Press Enter to keep a secret that is already set;
  4. uploads the app in one commit. Only the app's own files go up: never .env, recordings,
     tests or virtual environments, and it stops if it finds an API key written in the code.

Run it again after changing the app to upload the new version. Other commands:

    python deploy_space.py --dry-run    list the files that would be uploaded
    python deploy_space.py --check      build state, mounted storage and the latest log lines
    python deploy_space.py --space other-name --bucket other-bucket
"""

from __future__ import annotations

import argparse
import getpass
import re
import subprocess
import sys
from pathlib import Path

from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi, Volume
from huggingface_hub.errors import (EntryNotFoundError, HfHubHTTPError, LocalTokenNotFoundError,
                                    RepositoryNotFoundError)

ROOT = Path(__file__).resolve().parent
MARKER = "Uploaded with `deploy_space.py`"   # in the Space README this script writes
DATA_MOUNT = "/home/user/app/data"      # DATA_DIR in the Dockerfile
DEFAULT_SPACE = "icpac-minutes"
SECRETS = [
    ("GROQ_API_KEY", "Groq key, for Whisper transcription"),
    ("ANTHROPIC_API_KEY", "Anthropic key, for Claude reports"),
    ("APP_PASSWORD", "team password for signing in to the app"),
]
KEY_PATTERNS = re.compile(
    r"sk-ant-[A-Za-z0-9_-]{20,}|gsk_[A-Za-z0-9]{20,}|sk-or-v1-[A-Za-z0-9]{20,}|hf_[A-Za-z0-9]{30,}"
    r"|sk-(?:proj-)?[A-Za-z0-9_-]{32,}")


def space_files(root: Path) -> list[Path]:
    """The app's own files: code at the top level, templates and static assets."""
    root = Path(root)
    files = [root / "Dockerfile", root / "requirements.txt"]
    files += sorted(p for p in root.glob("*.py") if p.name != "deploy_space.py")
    for folder in ("templates", "static"):
        for path in sorted((root / folder).rglob("*")):
            parts = path.relative_to(root).parts
            if path.is_file() and not any(part.startswith(".") or part == "__pycache__" for part in parts) \
                    and path.suffix != ".pyc":
                files.append(path)
    return [p for p in files if p.is_file()]


def find_keys(files: list[Path], root: Path) -> list[str]:
    """Files that contain something shaped like an API key."""
    return [p.relative_to(root).as_posix() for p in files
            if KEY_PATTERNS.search(p.read_bytes().decode("utf-8", errors="ignore"))]


def space_readme() -> str:
    return """---
title: ICPAC Minutes
emoji: 🎙️
colorFrom: green
colorTo: yellow
sdk: docker
app_port: 8000
pinned: false
short_description: Meeting recordings to transcripts, reports and slides
---

# ICPAC Minutes

Records Teams and Google Meet calls in English or Kiswahili, transcribes them with Whisper
(Groq) and writes the report, slides and transcript with Claude. Slides presented in a
meeting can be attached so the report gets names and figures right.

Uploaded with `deploy_space.py` from the app's repository; change the app there and run the
script again rather than editing files here.

- Sign in with the team password (`APP_PASSWORD` secret).
- Secrets: `GROQ_API_KEY`, `ANTHROPIC_API_KEY`, `APP_PASSWORD`; optional `CLAUDE_REPORT_MODEL`.
- Meetings are kept in the storage bucket mounted at `/home/user/app/data`.
  `/health` reports `"storage": {"persistent": true}` when it is attached.
- Open the app at its own address (https://OWNER-NAME.hf.space), not inside the Hugging Face
  page: sign-in and screen capture need the app in its own tab.
"""


def made_by_this_script(api: HfApi, space_id: str) -> bool:
    """An empty Space, or one whose README this script wrote. Any other Space is left alone,
    because an update removes files the app no longer has."""
    files = set(api.list_repo_files(space_id, repo_type="space")) - {".gitattributes", "README.md"}
    if not files:
        return True
    try:
        path = api.hf_hub_download(space_id, "README.md", repo_type="space")
    except (EntryNotFoundError, HfHubHTTPError):
        return False
    return MARKER in Path(path).read_text(encoding="utf-8", errors="ignore")


def subdomain(space_id: str) -> str:
    return re.sub(r"[^a-z0-9-]", "-", space_id.replace("/", "-").lower())


def git_version(root: Path) -> str:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root, capture_output=True,
                             text=True, timeout=10)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def check(api: HfApi, space_id: str) -> int:
    runtime = api.get_space_runtime(space_id)
    print(f"Space:    https://huggingface.co/spaces/{space_id}")
    print(f"App:      https://{subdomain(space_id)}.hf.space")
    print(f"State:    {runtime.stage} on {runtime.hardware}")
    for v in runtime.volumes or []:
        print(f"Storage:  {v.type} {v.source} mounted at {v.mount_path}")
    if not runtime.volumes:
        print("Storage:  none attached; meetings will be lost when the Space restarts")
    build = runtime.stage in ("BUILDING", "BUILD_ERROR", "CONFIG_ERROR")
    try:
        lines = list(api.fetch_space_logs(space_id, build=build))
    except HfHubHTTPError as exc:
        lines = [f"(could not read the logs: {exc})\n"]
    print(f"\nLast {'build' if build else 'run'} log lines:")
    print("".join(lines[-30:]).rstrip() or "(empty)")
    return 0


def main(argv: list[str] | None = None, api: HfApi | None = None, root: Path = ROOT, ask=getpass.getpass) -> int:
    parser = argparse.ArgumentParser(description="Upload this app to a Hugging Face Space.")
    parser.add_argument("--space", default=DEFAULT_SPACE, help="Space name (default: %(default)s)")
    parser.add_argument("--bucket", help="storage bucket name (default: SPACE-data)")
    parser.add_argument("--dry-run", action="store_true", help="list the files and stop")
    parser.add_argument("--check", action="store_true", help="show build state and latest logs")
    args = parser.parse_args(argv)
    api = api or HfApi()
    root = Path(root)

    files = space_files(root)
    leaked = find_keys(files, root)
    if leaked:
        print("Stopped: these files contain what looks like an API key, so nothing was uploaded:")
        for name in leaked:
            print(f"  {name}")
        print("Move the key into the Space's secrets and remove it from the file.")
        return 1
    if args.dry_run:
        print(f"{len(files) + 1} files would be uploaded (README.md is written by this script):")
        for path in files:
            print(f"  {path.relative_to(root).as_posix()}")
        return 0

    try:
        me = api.whoami()["name"]
    except (LocalTokenNotFoundError, HfHubHTTPError):
        print("Not signed in to Hugging Face. Run `hf auth login` with a write token, then run this again.")
        return 1
    space_id = f"{me}/{args.space}"
    bucket_id = f"{me}/{args.bucket or args.space + '-data'}"
    if args.check:
        return check(api, space_id)

    progress = {"step": "looking up the Space"}
    try:
        return deploy(api, root, files, space_id, bucket_id, ask, progress)
    except HfHubHTTPError as exc:
        print(f"Stopped while {progress['step']}: {exc}")
        print("Steps that finished are kept. Fix the problem (for example, use a token with write access), "
              "then run the script again: it carries on from where it stopped.")
        return 1


def deploy(api: HfApi, root: Path, files: list[Path], space_id: str, bucket_id: str, ask, progress: dict) -> int:
    """Create or update the bucket and Space, then upload. progress["step"] names the current step."""
    def step(name: str) -> None:
        progress["step"] = name

    step("looking up the Space")
    try:
        api.space_info(space_id)
        exists = True
    except RepositoryNotFoundError:
        exists = False
    if exists and not made_by_this_script(api, space_id):
        print(f"Stopped: the Space {space_id} was not made by this script, so it was left alone. "
              "Choose a different name with --space.")
        return 1
    step("reading the Space's secrets")
    current = set(api.get_space_secrets(space_id)) if exists else set()

    print(f"{'Updating' if exists else 'Creating'} the Space {space_id}.")
    secrets = {}
    for key, label in SECRETS:
        state = "set; press Enter to keep it" if key in current else "not set yet"
        value = ask(f"{key} ({label}; {state}): ").strip()
        if value:
            secrets[key] = value
    if "APP_PASSWORD" not in secrets and "APP_PASSWORD" not in current:
        print("Stopped: the app needs a team password (APP_PASSWORD) before it can go online. Nothing was changed.")
        return 1

    volume = Volume(type="bucket", source=bucket_id, mount_path=DATA_MOUNT)
    step("creating the storage bucket")
    api.create_bucket(bucket_id, private=True, exist_ok=True)
    if not exists:
        step("creating the Space")
        # REPORT_PROVIDER=claude: a missing Anthropic key then says so, instead of asking for an OpenRouter key.
        api.create_repo(space_id, repo_type="space", space_sdk="docker", visibility="protected",
                        space_volumes=[volume], space_variables=[{"key": "REPORT_PROVIDER", "value": "claude"}],
                        exist_ok=True)
        print(f"Created a protected Space with the private bucket {bucket_id} as its data folder.")
    else:
        step("attaching the storage bucket")
        volumes = list(api.get_space_runtime(space_id).volumes or [])
        if not any(v.type == "bucket" and v.source == bucket_id and v.mount_path == DATA_MOUNT for v in volumes):
            api.set_space_volumes(space_id, [v for v in volumes if v.mount_path != DATA_MOUNT] + [volume])
            print(f"Mounted the private bucket {bucket_id} as the app's data folder.")
    step("saving the secrets")
    for key, value in secrets.items():
        api.add_space_secret(space_id, key, value)
    if secrets:
        print(f"Saved secrets: {', '.join(secrets)}.")

    step("uploading the app")
    wanted = {p.relative_to(root).as_posix(): p for p in files}
    operations = [CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=space_readme().encode("utf-8"))]
    operations += [CommitOperationAdd(path_in_repo=name, path_or_fileobj=str(path)) for name, path in wanted.items()]
    keep = set(wanted) | {"README.md", ".gitattributes"}
    stale = [name for name in api.list_repo_files(space_id, repo_type="space") if name not in keep]
    operations += [CommitOperationDelete(path_in_repo=name) for name in stale]
    version = git_version(root)
    info = api.create_commit(space_id, operations, repo_type="space",
                             commit_message=f"Deploy ICPAC Minutes{' ' + version if version else ''}")
    print(f"Uploaded {len(wanted) + 1} files{f' and removed {len(stale)} old ones' if stale else ''}: {info.commit_url}")
    print()
    print("The Space is building now; the first build takes a few minutes.")
    print(f"  App (share this with the team): https://{subdomain(space_id)}.hf.space")
    print(f"  Settings and logs:              https://huggingface.co/spaces/{space_id}/settings")
    print("  Check the build from here:      python deploy_space.py --check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
