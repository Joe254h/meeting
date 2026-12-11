"""deploy_space.py against a stand-in for the Hugging Face API: which files go up, the key
check that stops an upload, the bucket mount, visibility, secrets and the one commit."""

import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KIKAO_NO_AUTOAPP"] = "1"

import deploy_space  # noqa: E402
from huggingface_hub import Volume  # noqa: E402
from huggingface_hub.errors import EntryNotFoundError, HfHubHTTPError, RepositoryNotFoundError  # noqa: E402
import httpx  # noqa: E402


def make_tree(root: Path) -> Path:
    files = {
        "Dockerfile": "FROM python\n", "requirements.txt": "Flask\n", "app.py": "x = 1\n",
        "materials.py": "", "templates/index.html": "<html>", "static/js/app.js": "1",
        "static/icpac-logo.svg": "<svg/>",
        # never uploaded
        ".env": "ANTHROPIC_API_KEY=secret", ".env.local": "x", "data/sessions/a/audio.webm": "a",
        "tests/test_app.py": "", ".venv/lib/x.py": "", "__pycache__/app.cpython-311.pyc": "",
        "static/js/__pycache__/x.pyc": "", "test_key.ps1": "$k='x'", "Dockerfile.space": "",
        "README.md": "# repo readme", "README.space.md": "", "start-space.sh": "", "deploy_space.py": "",
        "app.log": "", "notes.txt": "",
    }
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_only_the_app_files_are_uploaded(tmp_path):
    names = sorted(p.relative_to(tmp_path).as_posix() for p in deploy_space.space_files(make_tree(tmp_path)))
    assert names == ["Dockerfile", "app.py", "materials.py", "requirements.txt",
                     "static/icpac-logo.svg", "static/js/app.js", "templates/index.html"]


def test_the_real_app_has_everything_the_space_needs():
    names = {p.relative_to(ROOT).as_posix() for p in deploy_space.space_files(ROOT)}
    for needed in ("Dockerfile", "requirements.txt", "app.py", "services.py", "materials.py", "claude_writer.py",
                   "exports.py", "templates/index.html", "templates/login.html", "static/js/app.js",
                   "static/js/capture.js", "static/css/app.css", "static/vendor/marked.min.js"):
        assert needed in names
    assert not any(n.startswith(("tests/", "data/")) or n.startswith(".env") for n in names)


def test_space_settings_match_the_dockerfile():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert f"DATA_DIR={deploy_space.DATA_MOUNT}" in dockerfile
    port = re.search(r"PORT=(\d+)", dockerfile).group(1)
    readme = deploy_space.space_readme()
    assert readme.startswith("---\n")
    assert "sdk: docker\n" in readme and f"app_port: {port}\n" in readme


def test_an_api_key_in_the_code_stops_the_upload(tmp_path):
    root = make_tree(tmp_path)
    (root / "app.py").write_text('KEY = "sk-ant-api03-' + "a" * 40 + '"\n')
    (root / "static/js/app.js").write_text('const k = "gsk_' + "b" * 40 + '";')
    found = deploy_space.find_keys(deploy_space.space_files(root), root)
    assert found == ["app.py", "static/js/app.js"]


class FakeApi:
    def __init__(self, exists=False, volumes=None, secrets=(), readme=None):
        self.exists = exists
        self.readme = deploy_space.space_readme() if readme is None else readme
        self.volumes = list(volumes or [])
        self.secret_names = set(secrets)
        self.calls = []
        self.secrets = {}
        self.commit = None

    def whoami(self):
        return {"name": "joe254h"}

    def space_info(self, repo_id):
        if not self.exists:
            raise RepositoryNotFoundError("missing", response=SimpleNamespace(headers={}, status_code=404, request=None))
        return SimpleNamespace(id=repo_id)

    def hf_hub_download(self, repo_id, filename, repo_type=None, **kw):
        if not self.readme:
            raise EntryNotFoundError("no README")
        path = Path(kw.get("cache_dir") or os.environ.get("TMPDIR", "/tmp")) / f"readme-{id(self)}.md"
        path.write_text(self.readme)
        return str(path)

    def create_bucket(self, bucket_id, **kw):
        if getattr(self, "bucket_error", None):
            raise self.bucket_error
        self.calls.append(("create_bucket", bucket_id, kw))

    def create_repo(self, repo_id, **kw):
        self.calls.append(("create_repo", repo_id, kw))

    def get_space_runtime(self, repo_id):
        return SimpleNamespace(volumes=self.volumes, stage="RUNNING", hardware="cpu-basic")

    def set_space_volumes(self, repo_id, volumes):
        self.calls.append(("set_space_volumes", repo_id, volumes))

    def get_space_secrets(self, repo_id):
        return {name: object() for name in self.secret_names}

    def add_space_secret(self, repo_id, key, value):
        self.secrets[key] = value

    def list_repo_files(self, repo_id, repo_type=None):
        return [".gitattributes", "README.md", "app.py", "old_module.py"] if self.exists else [".gitattributes"]

    def create_commit(self, repo_id, operations, commit_message, repo_type=None):
        self.commit = (repo_id, list(operations), commit_message, repo_type)
        return SimpleNamespace(commit_url="https://huggingface.co/spaces/joe254h/icpac-minutes/commit/abc")


def answers(values):
    values = dict(values)
    return lambda prompt: values.get(prompt.split(" ")[0], "")


def test_first_deploy_creates_bucket_and_protected_space_then_uploads_once(tmp_path, capsys):
    root = make_tree(tmp_path)
    api = FakeApi()
    code = deploy_space.main([], api=api, root=root,
                             ask=answers({"GROQ_API_KEY": "gsk_live", "ANTHROPIC_API_KEY": "sk-ant-live",
                                          "APP_PASSWORD": "team pass"}))
    assert code == 0
    bucket = ("create_bucket", "joe254h/icpac-minutes-data", {"private": True, "exist_ok": True})
    assert api.calls[0] == bucket
    kind, space, kw = api.calls[1]
    assert (kind, space) == ("create_repo", "joe254h/icpac-minutes")
    assert kw["repo_type"] == "space" and kw["space_sdk"] == "docker" and kw["visibility"] == "protected"
    # without this, a missing Anthropic key would fall back to OpenRouter and ask for its key instead
    assert kw["space_variables"] == [{"key": "REPORT_PROVIDER", "value": "claude"}]
    assert kw["space_volumes"] == [Volume(type="bucket", source="joe254h/icpac-minutes-data",
                                          mount_path=deploy_space.DATA_MOUNT)]
    assert api.secrets == {"GROQ_API_KEY": "gsk_live", "ANTHROPIC_API_KEY": "sk-ant-live", "APP_PASSWORD": "team pass"}

    repo_id, ops, _, repo_type = api.commit
    assert repo_type == "space"
    added = sorted(op.path_in_repo for op in ops if type(op).__name__ == "CommitOperationAdd")
    assert added == ["Dockerfile", "README.md", "app.py", "materials.py", "requirements.txt",
                     "static/icpac-logo.svg", "static/js/app.js", "templates/index.html"]
    out = capsys.readouterr().out
    assert "https://joe254h-icpac-minutes.hf.space" in out
    assert "gsk_live" not in out and "sk-ant-live" not in out and "team pass" not in out


def test_new_space_without_a_password_is_refused(tmp_path):
    api = FakeApi()
    code = deploy_space.main([], api=api, root=make_tree(tmp_path), ask=answers({"GROQ_API_KEY": "g"}))
    assert code == 1 and api.commit is None and not api.calls


def test_update_keeps_settings_adds_the_bucket_and_removes_old_files(tmp_path):
    root = make_tree(tmp_path)
    other = Volume(type="model", source="joe254h/whisper", mount_path="/models", read_only=True)
    api = FakeApi(exists=True, volumes=[other], secrets={"GROQ_API_KEY", "ANTHROPIC_API_KEY", "APP_PASSWORD"})
    assert deploy_space.main([], api=api, root=root, ask=answers({})) == 0
    assert not any(c[0] == "create_repo" for c in api.calls)          # visibility left as it is
    (kind, _, volumes), = [c for c in api.calls if c[0] == "set_space_volumes"]
    assert volumes[0] == other and volumes[1].mount_path == deploy_space.DATA_MOUNT
    assert api.secrets == {}                                           # Enter keeps the current secrets
    deleted = [op.path_in_repo for op in api.commit[1] if type(op).__name__ == "CommitOperationDelete"]
    assert deleted == ["old_module.py"]


def test_update_with_the_bucket_already_mounted_leaves_volumes_alone(tmp_path):
    mounted = Volume(type="bucket", source="joe254h/icpac-minutes-data", mount_path=deploy_space.DATA_MOUNT)
    api = FakeApi(exists=True, volumes=[mounted], secrets={"GROQ_API_KEY", "ANTHROPIC_API_KEY", "APP_PASSWORD"})
    assert deploy_space.main([], api=api, root=make_tree(tmp_path), ask=answers({})) == 0
    assert not any(c[0] == "set_space_volumes" for c in api.calls)


def test_a_key_in_the_code_stops_before_anything_is_created(tmp_path, capsys):
    root = make_tree(tmp_path)
    (root / "app.py").write_text('KEY = "sk-ant-api03-' + "a" * 40 + '"\n')
    api = FakeApi()
    assert deploy_space.main([], api=api, root=root, ask=answers({"APP_PASSWORD": "p"})) == 1
    assert not api.calls and api.commit is None
    assert "app.py" in capsys.readouterr().out


def test_not_signed_in_explains_what_to_run(tmp_path, capsys):
    api = FakeApi()
    api.whoami = lambda: (_ for _ in ()).throw(deploy_space.LocalTokenNotFoundError("no token"))
    assert deploy_space.main([], api=api, root=make_tree(tmp_path), ask=answers({})) == 1
    assert "hf auth login" in capsys.readouterr().out


def test_dry_run_lists_files_without_touching_the_hub(tmp_path, capsys):
    api = FakeApi()
    assert deploy_space.main(["--dry-run"], api=api, root=make_tree(tmp_path), ask=answers({})) == 0
    assert not api.calls and api.commit is None
    assert "templates/index.html" in capsys.readouterr().out


def test_refuses_to_overwrite_a_space_this_script_did_not_make(tmp_path, capsys):
    api = FakeApi(exists=True, readme="---\ntitle: ICPAC Rapporteur\nsdk: docker\n---\nOld GPU build",
                  secrets={"APP_PASSWORD"})
    assert deploy_space.main(["--space", "icpac-rapporteur"], api=api, root=make_tree(tmp_path), ask=answers({})) == 1
    assert api.commit is None and not api.calls
    out = capsys.readouterr().out
    assert "was not made by this script" in out and "--space" in out


def test_a_hub_error_names_the_step_and_says_it_is_safe_to_retry(tmp_path, capsys):
    api = FakeApi()
    response = httpx.Response(403, request=httpx.Request("POST", "https://huggingface.co/api/buckets"))
    api.bucket_error = HfHubHTTPError("403 Forbidden: this token cannot create buckets", response=response)
    code = deploy_space.main([], api=api, root=make_tree(tmp_path), ask=answers({"APP_PASSWORD": "p"}))
    assert code == 1 and api.commit is None
    out = capsys.readouterr().out
    assert "creating the storage bucket" in out and "this token cannot create buckets" in out
    assert "run the script again" in out and "Traceback" not in out
