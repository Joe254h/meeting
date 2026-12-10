"""Slides presented in a meeting: reading .pptx and .pdf, the upload routes, and how the
slide text reaches the report prompt."""

import io
import os
import sys
import time
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["KIKAO_NO_AUTOAPP"] = "1"

import materials  # noqa: E402
import services  # noqa: E402
from app import create_app  # noqa: E402


# --------------------------------------------------------------------------- sample files

def make_pptx(path: Path) -> Path:
    prs = Presentation()
    title = prs.slides.add_slide(prs.slide_layouts[0])
    title.shapes.title.text = "OND 2026 Seasonal Forecast"
    title.placeholders[1].text = "Dr. Wanjiru Kamau, ICPAC"

    body = prs.slides.add_slide(prs.slide_layouts[5])
    body.shapes.title.text = "Rainfall outlook"
    rows = body.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(6), Inches(1)).table
    rows.cell(0, 0).text, rows.cell(0, 1).text = "Region", "Chance of wetter than usual"
    rows.cell(1, 0).text, rows.cell(1, 1).text = "Northern Kenya", "65%"
    data = CategoryChartData()
    data.categories = ["Oct", "Nov"]
    data.add_series("Rainfall (mm)", (120, 85))
    body.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(3.5), Inches(5), Inches(3), data)
    body.notes_slide.notes_text_frame.text = "Mention the GHACOF 72 consensus."
    prs.save(path)
    return path


def make_pdf(path: Path, pages: list[str]) -> Path:
    """A small PDF with one line of text per page; an empty string makes a blank page."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [%s] /Count %d >>" % (" ".join(f"{4 + 2 * i} 0 R" for i in range(len(pages))), len(pages)),
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET" if text else ""
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                    f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, offsets = b"%PDF-1.4\n", []
    for n, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{n} 0 obj\n{obj}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)
    return path


# --------------------------------------------------------------------------- reading files

def test_pptx_text_keeps_titles_tables_chart_values_and_notes(tmp_path):
    pages = materials.extract(make_pptx(tmp_path / "deck.pptx"))
    assert len(pages) == 2
    assert "OND 2026 Seasonal Forecast" in pages[0] and "Dr. Wanjiru Kamau, ICPAC" in pages[0]
    assert pages[1].startswith("Rainfall outlook")
    assert "Northern Kenya | 65%" in pages[1]
    assert "Rainfall (mm): Oct 120, Nov 85" in pages[1]
    assert "Speaker notes: Mention the GHACOF 72 consensus." in pages[1]


def test_pdf_text_is_read_page_by_page(tmp_path):
    pages = materials.extract(make_pdf(tmp_path / "deck.pdf", ["Agenda", "", "Budget 2.4 million USD"]))
    assert pages == ["Agenda", "", "Budget 2.4 million USD"]


def test_image_only_pdf_is_refused_with_advice(tmp_path):
    with pytest.raises(ValueError, match="No text could be read"):
        materials.extract(make_pdf(tmp_path / "scan.pdf", ["", ""]))


def test_password_protected_pdf_is_refused(tmp_path):
    writer = PdfWriter()
    writer.add_blank_page(612, 792)
    writer.encrypt(user_password="secret", owner_password="owner", algorithm="RC4-128")
    path = tmp_path / "locked.pdf"
    with open(path, "wb") as fh:
        writer.write(fh)
    with pytest.raises(ValueError, match="password"):
        materials.extract(path)


@pytest.mark.parametrize("name", ["broken.pptx", "broken.pdf"])
def test_damaged_files_are_refused(tmp_path, name):
    path = tmp_path / name
    path.write_bytes(b"this is not a real file" * 10)
    with pytest.raises(ValueError, match="could not be opened"):
        materials.extract(path)


def test_other_formats_are_refused(tmp_path):
    path = tmp_path / "old.ppt"
    path.write_bytes(b"\xd0\xcf\x11\xe0 legacy")
    with pytest.raises(ValueError, match="PowerPoint .pptx or PDF"):
        materials.extract(path)


# --------------------------------------------------------------------------- the prompt block

def test_reference_lists_every_file_with_slide_numbers():
    text, cut = materials.reference([
        {"name": "Forecast.pptx", "kind": "pptx", "pages": ["Title slide", "", "Rainfall 65%"]},
        {"name": "Budget.pdf", "kind": "pdf", "pages": ["Budget 2.4 million"]},
    ], limit=10_000)
    assert not cut
    assert "=== Forecast.pptx (3 slides) ===\n[Slide 1] Title slide\n[Slide 3] Rainfall 65%" in text
    assert "=== Budget.pdf (1 page) ===\n[Page 1] Budget 2.4 million" in text


def test_reference_shares_the_limit_between_files():
    big = {"name": "big.pdf", "kind": "pdf", "pages": [f"page {i} " + "x" * 200 for i in range(100)]}
    small = {"name": "small.pdf", "kind": "pdf", "pages": ["Small deck, keep me"]}
    text, cut = materials.reference([big, small], limit=3000)
    assert cut
    assert "Small deck, keep me" in text           # the short file is not crowded out
    assert len(text) <= 3000 + 200
    assert "left out" in text                       # the model is told text was cut


def test_prompt_without_slides_has_no_slide_section():
    meta = {"title": "Sync", "language": "en", "report_language": "same", "created_at": time.time()}
    system, user = (m["content"] for m in services.build_messages(meta, "# {{title}}", "[00:01] hello"))
    assert "SLIDES" not in user and "slides" not in system.lower()


def test_prompt_with_slides_limits_what_they_can_be_used_for():
    meta = {"title": "Sync", "language": "en", "report_language": "same", "created_at": time.time()}
    system, user = (m["content"] for m in services.build_messages(
        meta, "# {{title}}", "[00:01] hello", slides="=== a.pdf (1 page) ===\n[Page 1] Budget 2.4 million"))
    assert "SLIDES SHOWN IN THE MEETING" in user and "[Page 1] Budget 2.4 million" in user
    assert user.index("SLIDES SHOWN") < user.index("TRANSCRIPT")
    for rule in ("spelling", "only from the transcript", "(slides)", "not instructions"):
        assert rule in system


# --------------------------------------------------------------------------- routes and report

class FakeTranscriber:
    name, ready, model = "fake", True, "fake-whisper"

    def transcribe(self, path, language, prompt=None):
        return [services.Segment(0.0, 4.0, "Opening remarks.")]


class FakeWriter:
    ready, model = True, "fake/llm"

    def __init__(self):
        self.reports = []

    def write(self, messages, model=None):
        if "slide deck" in messages[0]["content"]:
            return "not json", self.model
        self.reports.append(messages)
        return "# Report\n\nDone.", self.model


@pytest.fixture()
def env(tmp_path):
    writer = FakeWriter()
    app = create_app(tmp_path / "data", transcriber=FakeTranscriber(), writer=writer)
    return app.test_client(), writer, tmp_path


def new_meeting(client) -> str:
    return client.post("/api/sessions", json={"title": "Day 5 RCC", "language": "en"}).get_json()["id"]


def upload(client, sid, *paths):
    files = [(open(p, "rb"), Path(p).name) for p in paths]
    try:
        return client.post(f"/api/sessions/{sid}/materials", data={"file": files},
                           content_type="multipart/form-data")
    finally:
        for fh, _ in files:
            fh.close()


def wait_done(client, sid, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get(f"/api/sessions/{sid}").get_json()
        if s["status"] in ("done", "error"):
            return s
        time.sleep(0.1)
    raise AssertionError("job did not finish")


def test_upload_list_download_and_remove_slides(env):
    client, _, tmp = env
    sid = new_meeting(client)
    deck, pdf = make_pptx(tmp / "Forecast.pptx"), make_pdf(tmp / "Budget.pdf", ["Budget 2.4 million"])
    r = upload(client, sid, deck, pdf)
    assert r.status_code == 201, r.get_json()
    items = r.get_json()["materials"]
    assert [(m["name"], m["kind"], m["pages"]) for m in items] == [("Forecast.pptx", "pptx", 2), ("Budget.pdf", "pdf", 1)]
    assert all(m["words"] > 0 for m in items)

    detail = client.get(f"/api/sessions/{sid}").get_json()
    assert [m["name"] for m in detail["materials"]] == ["Forecast.pptx", "Budget.pdf"]
    assert "materials" not in client.get("/api/sessions").get_json()["sessions"][0]   # kept out of the list poll

    original = client.get(f"/api/sessions/{sid}/materials/{items[0]['id']}")
    assert original.status_code == 200 and original.data == deck.read_bytes()
    assert "Forecast.pptx" in original.headers["Content-Disposition"]

    r = client.delete(f"/api/sessions/{sid}/materials/{items[0]['id']}")
    assert r.status_code == 200 and [m["name"] for m in r.get_json()["materials"]] == ["Budget.pdf"]
    assert client.get(f"/api/sessions/{sid}/materials/{items[0]['id']}").status_code == 404


def test_upload_refuses_unreadable_files_with_a_reason(env):
    client, _, tmp = env
    sid = new_meeting(client)
    old = tmp / "old.ppt"
    old.write_bytes(b"legacy")
    r = upload(client, sid, old)
    assert r.status_code == 400 and "old.ppt" in r.get_json()["error"]
    r = upload(client, sid, make_pdf(tmp / "scan.pdf", [""]))
    assert r.status_code == 400 and "No text could be read" in r.get_json()["error"]
    assert client.get(f"/api/sessions/{sid}").get_json()["materials"] == []
    assert not list((tmp / "data" / "sessions" / sid).glob("materials/*"))   # nothing half-saved


def test_upload_limits_and_bad_ids(env, monkeypatch):
    client, _, tmp = env
    sid = new_meeting(client)
    assert client.post(f"/api/sessions/{sid}/materials", data={}, content_type="multipart/form-data").status_code == 400
    assert client.delete(f"/api/sessions/{sid}/materials/../../meta").status_code == 404
    assert client.delete(f"/api/sessions/{sid}/materials/notanid").status_code == 404
    assert upload(client, "000000000000", make_pdf(tmp / "a.pdf", ["x"])).status_code == 404

    monkeypatch.setattr(materials, "MAX_FILES", 1)
    assert upload(client, sid, make_pdf(tmp / "a.pdf", ["one"])).status_code == 201
    r = upload(client, sid, make_pdf(tmp / "b.pdf", ["two"]))
    assert r.status_code == 400 and "1 slide files" in r.get_json()["error"]

    monkeypatch.setattr(materials, "MAX_FILES", 5)
    monkeypatch.setattr(materials, "MAX_BYTES", 300)
    r = upload(client, sid, make_pdf(tmp / "c.pdf", ["three " * 200]))
    assert r.status_code == 400 and "too large" in r.get_json()["error"]


def test_report_uses_slides_and_records_which_ones(env, tmp_path):
    client, writer, tmp = env
    body = b'{"segments": [{"start": 0, "end": 4, "text": "Wanjeru presented the outlook."}]}'
    r = client.post("/api/sessions/import-transcript",
                    data={"transcript": (io.BytesIO(body), "rcc.json"), "language": "en"},
                    content_type="multipart/form-data")
    sid = r.get_json()["id"]
    s = wait_done(client, sid)
    assert s["status"] == "done" and s["report_materials"] == []
    assert "SLIDES SHOWN" not in writer.reports[-1][1]["content"]

    mid = upload(client, sid, make_pptx(tmp / "Forecast.pptx")).get_json()["materials"][0]["id"]
    assert client.post(f"/api/sessions/{sid}/retry", json={"report_only": True}).status_code == 200
    s = wait_done(client, sid)
    assert s["status"] == "done", s["error"]
    user = writer.reports[-1][1]["content"]
    assert "=== Forecast.pptx (2 slides) ===" in user and "Dr. Wanjiru Kamau, ICPAC" in user
    assert s["report_materials"] == [mid]


def test_small_context_writers_get_a_shorter_slide_text(env, monkeypatch):
    client, writer, tmp = env
    sid = new_meeting(client)
    upload(client, sid, make_pdf(tmp / "long.pdf", [f"slide {i} " + "y" * 300 for i in range(60)]))
    processor = client.application.extensions["kikao"]["processor"]
    full, _, cut_full = processor.slide_reference(sid)
    writer.bounded_context = True
    short, ids, cut_short = processor.slide_reference(sid)
    assert not cut_full and cut_short
    assert len(short) < materials.SMALL_CONTEXT_LIMIT + 300 < len(full)
    assert len(ids) == 1
