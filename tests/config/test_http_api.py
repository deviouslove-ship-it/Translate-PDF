"""HTTP API fail-closed and auth tests (no translation subprocess)."""

from fastapi.testclient import TestClient
from vipdftranslate.http_api import create_app


def _text_pdf_bytes() -> bytes:
    import io

    import fitz

    doc = fitz.open()
    page = doc.new_page()
    page.insert_text(
        (72, 72), "Hello contract clause one two.", fontname="helv", fontsize=12
    )
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


def test_meta_and_lang_defaults():
    client = TestClient(create_app())
    r = client.get("/api/meta")
    assert r.status_code == 200
    body = r.json()
    assert body["lang_out"] == "vi"
    assert body["langs_in"] == ["en", "zh"]
    assert body["default_service"] == "google"
    assert body["max_upload_mb"] == 50
    assert body["max_pages"] == 300
    modes = {m["key"] for m in body["layout_modes"]}
    assert modes == {"strict", "flow"}


def test_reject_invalid_layout_mode():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        data={"layout_mode": "compact"},
        files=[("files", ("x.pdf", _text_pdf_bytes(), "application/pdf"))],
    )
    assert r.status_code == 400
    assert (
        "layout" in r.json()["detail"].lower()
        or "trình bày" in r.json()["detail"].lower()
    )


def test_reject_non_pdf_bytes():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        files=[("files", ("x.pdf", b"not-a-pdf", "application/pdf"))],
    )
    assert r.status_code == 400
    assert "PDF" in r.json()["detail"]


def test_reject_empty_pdf():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        files=[("files", ("x.pdf", b"", "application/pdf"))],
    )
    assert r.status_code == 400


def test_reject_unsupported_language():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        data={"lang_in": "fr"},
        files=[("files", ("x.pdf", _text_pdf_bytes(), "application/pdf"))],
    )
    assert r.status_code == 400
    assert (
        "language" in r.json()["detail"].lower()
        or "ngôn ngữ" in r.json()["detail"].lower()
        or "Unsupported" in r.json()["detail"]
    )


def test_reject_glossary_on_google():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        data={"service": "google"},
        files=[
            ("files", ("x.pdf", _text_pdf_bytes(), "application/pdf")),
            ("glossary", ("g.csv", b"source,target,tgt_lng\nfoo,bar,vi\n", "text/csv")),
        ],
    )
    assert r.status_code == 400
    assert "glossary" in r.json()["detail"].lower()


def test_auth_required_on_meta_and_jobs():
    app = create_app(auth_tokens={"s3cret"})
    client = TestClient(app)
    assert client.get("/api/meta").status_code == 401
    assert (
        client.get("/api/meta", headers={"x-auth-token": "s3cret"}).status_code == 200
    )
    assert client.get("/api/jobs/nope").status_code == 401
    assert client.get("/api/jobs/nope?access_token=s3cret").status_code == 404


def test_missing_job_events():
    client = TestClient(create_app())
    r = client.get("/api/jobs/does-not-exist/events")
    assert r.status_code == 404


def test_meta_marks_ollama_path_and_testable():
    client = TestClient(create_app())
    body = client.get("/api/meta").json()
    ollama = next(e for e in body["engines"] if e["key"] == "ollama")
    assert ollama["testable"] is True
    keys = [f["key"] for f in ollama["fields"]]
    assert "ollama_path" in keys
    path_field = next(f for f in ollama["fields"] if f["key"] == "ollama_path")
    assert path_field["kind"] == "path"


def test_test_connection_unknown_service():
    client = TestClient(create_app())
    r = client.post("/api/test-connection", json={"service": "nope", "fields": {}})
    assert r.status_code == 400


def test_test_connection_ollama_ok(monkeypatch):
    from vipdftranslate import http_api

    def fake_probe(service, fields):
        assert service == "ollama"
        assert fields["ollama_host"] == "http://127.0.0.1:11434"
        return {
            "ok": True,
            "message": "Kết nối Ollama OK · 1 model",
            "models": ["gemma2"],
        }

    monkeypatch.setattr(http_api, "probe_service", fake_probe)
    client = TestClient(create_app())
    r = client.post(
        "/api/test-connection",
        json={"service": "ollama", "fields": {"ollama_host": "http://127.0.0.1:11434"}},
    )
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["models"] == ["gemma2"]


def test_pick_path_returns_selected(monkeypatch):
    from vipdftranslate import http_api

    monkeypatch.setattr(
        http_api, "native_pick_path", lambda kind, title: r"C:\Tools\ollama.exe"
    )
    client = TestClient(create_app())
    r = client.post("/api/pick-path", json={"kind": "file", "title": "Chọn"})
    assert r.status_code == 200
    body = r.json()
    assert body["cancelled"] is False
    assert body["path"].endswith("ollama.exe")


def test_inspect_text_pdf():
    client = TestClient(create_app())
    r = client.post(
        "/api/inspect",
        files=[("files", ("x.pdf", _text_pdf_bytes(), "application/pdf"))],
    )
    assert r.status_code == 200
    body = r.json()
    assert body["max_pages"] == 300
    assert len(body["files"]) == 1
    assert body["files"][0]["pages"] == 1
    assert body["files"][0]["chars"] > 0
    assert "error" not in body["files"][0]


def test_inspect_rejects_scanned():
    import io

    import fitz

    doc = fitz.open()
    doc.new_page()
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    client = TestClient(create_app())
    r = client.post(
        "/api/inspect",
        files=[("files", ("scan.pdf", buf.getvalue(), "application/pdf"))],
    )
    assert r.status_code == 200
    assert "error" in r.json()["files"][0]


def test_cancel_missing_job():
    client = TestClient(create_app())
    r = client.post("/api/jobs/does-not-exist/cancel")
    assert r.status_code == 404


def test_build_settings_accepts_ollama_path(tmp_path):
    from vipdftranslate.http_api import Job
    from vipdftranslate.http_api import build_settings

    exe = tmp_path / "ollama.exe"
    exe.write_bytes(b"")
    job = Job("abc", tmp_path / "job")
    settings = build_settings(
        job,
        "en",
        "ollama",
        {"ollama_host": "http://127.0.0.1:11434", "ollama_path": str(exe)},
        None,
        "",
        False,
        False,
        "strict",
    )
    assert settings.translate_engine_settings.ollama_path == str(exe)


def test_build_settings_forwards_pdf_layout_options(tmp_path):
    from vipdftranslate.http_api import Job
    from vipdftranslate.http_api import build_settings

    settings = build_settings(
        Job("pdf-options", tmp_path / "job"),
        "en",
        "google",
        {},
        None,
        "24,26",
        False,
        False,
        "strict",
        False,
        False,
        False,
        True,
        "serif",
    )

    assert settings.translation.primary_font_family == "serif"
    assert settings.pdf.enable_graphic_element_process is False
    assert settings.pdf.remove_non_formula_lines is True
    assert settings.pdf.no_remove_non_formula_lines is False
    assert settings.pdf.add_formula_placehold_hint is True


def test_pick_path_cancelled(monkeypatch):
    from vipdftranslate import http_api

    monkeypatch.setattr(http_api, "native_pick_path", lambda kind, title: None)
    client = TestClient(create_app())
    r = client.post("/api/pick-path", json={"kind": "folder"})
    assert r.status_code == 200
    assert r.json()["cancelled"] is True
    assert r.json()["path"] is None


def test_pick_path_reports_native_failure(monkeypatch):
    from vipdftranslate import http_api

    def fail_picker(kind, title):
        raise http_api.NativePickerError("timeout", "Hộp thoại đã hết thời gian chờ")

    monkeypatch.setattr(http_api, "native_pick_path", fail_picker)
    client = TestClient(create_app())
    r = client.post("/api/pick-path", json={"kind": "folder"})
    assert r.status_code == 504
    assert r.json()["detail"]["code"] == "timeout"


def test_windows_picker_selected_cancelled_and_invalid(monkeypatch):
    import subprocess
    from types import SimpleNamespace

    import pytest
    from vipdftranslate import http_api

    calls = []
    monkeypatch.setattr(http_api.shutil, "which", lambda name: "powershell.exe")
    monkeypatch.setenv("USERPROFILE", r"D:\portable\data\home")
    monkeypatch.setenv("VIPDF_OLD_PROFILE", r"C:\Users\Portable Tester")

    def run_selected(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout='{"status":"selected","path":"C:\\\\Bản dịch"}\n',
            stderr="",
        )

    monkeypatch.setattr(http_api.subprocess, "run", run_selected)
    assert http_api._pick_path_windows("folder", "Chọn") == r"C:\Bản dịch"
    assert "-STA" in calls[0][0]
    assert calls[0][1]["timeout"] == 300
    assert calls[0][1]["env"]["USERPROFILE"] == r"C:\Users\Portable Tester"

    monkeypatch.setattr(
        http_api.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0, stdout='{"status":"cancelled"}\n', stderr=""
        ),
    )
    assert http_api._pick_path_windows("folder", "Chọn") is None

    monkeypatch.setattr(
        http_api.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    with pytest.raises(http_api.NativePickerError, match="PowerShell") as exc:
        http_api._pick_path_windows("folder", "Chọn")
    assert exc.value.code == "picker_failed"

    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("powershell", 300)

    monkeypatch.setattr(http_api.subprocess, "run", timeout)
    with pytest.raises(http_api.NativePickerError) as exc:
        http_api._pick_path_windows("folder", "Chọn")
    assert exc.value.code == "timeout"


def test_windows_picker_cancel_does_not_open_tk(monkeypatch):
    from vipdftranslate import http_api

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(http_api.sys, "platform", "win32")
    monkeypatch.setattr(http_api, "_pick_path_windows", lambda kind, title: None)
    monkeypatch.setattr(
        http_api,
        "_pick_path_tk",
        lambda kind, title: (_ for _ in ()).throw(AssertionError("Tk fallback called")),
    )
    assert http_api.native_pick_path("folder", "Chọn") is None


def test_prepend_dir_to_path(tmp_path, monkeypatch):
    import os

    from vipdftranslate.translator.utils import prepend_dir_to_path

    monkeypatch.setenv("PATH", "orig-bin")
    prepend_dir_to_path(tmp_path)
    assert os.environ["PATH"].startswith(str(tmp_path.resolve()))


def test_reject_invalid_pages():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        data={"pages": "abc"},
        files=[("files", ("x.pdf", _text_pdf_bytes(), "application/pdf"))],
    )
    assert r.status_code == 400
    assert r.json()["detail"] == (
        "Phạm vi trang không hợp lệ. Dùng dạng 1,2,5-10 (để trống = toàn bộ)."
    )


def test_reject_docx_without_flow():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        data={"export_docx": "true", "layout_mode": "strict"},
        files=[("files", ("x.pdf", _text_pdf_bytes(), "application/pdf"))],
    )
    assert r.status_code == 400
    assert "flow" in r.json()["detail"].lower() or "word" in r.json()["detail"].lower()


def test_reject_both_outputs_disabled():
    client = TestClient(create_app())
    r = client.post(
        "/api/translate",
        data={"no_mono": "true", "no_dual": "true"},
        files=[("files", ("x.pdf", _text_pdf_bytes(), "application/pdf"))],
    )
    assert r.status_code == 400
    detail = r.json()["detail"].lower()
    assert (
        "mono" in detail
        or "dual" in detail
        or "định dạng" in detail
        or "word" in detail
    )


def test_glossary_term_count(tmp_path):
    from vipdftranslate.http_api import _glossary_term_count

    csv = tmp_path / "g.csv"
    csv.write_text(
        "source,target,tgt_lng\nForce Majeure,Bat kha khang,vi\nHello,Xin chao,vi\n",
        encoding="utf-8",
    )
    assert _glossary_term_count(csv) == 2
    assert _glossary_term_count(None) == 0


def _seed_done_job(app, tmp_path, job_id="job1", with_docx=False):
    from vipdftranslate.http_api import Job

    job = Job(job_id, tmp_path / job_id)
    src = job.uploads_dir / "hop_dong.pdf"
    src.write_bytes(b"%PDF")
    job.files = [src]
    mono = job.output_dir / "hop_dong.vi.mono.pdf"
    dual = job.output_dir / "hop_dong.vi.dual.pdf"
    mono.write_bytes(b"%PDF-mono")
    dual.write_bytes(b"%PDF-dual")
    job.results[src.name] = {"mono": mono, "dual": dual}
    if with_docx:
        docx = job.output_dir / "hop_dong.vi.docx"
        docx.write_bytes(b"PK")
        job.results[src.name]["docx"] = docx
    job.done = True
    job.service = "google"
    app.state.jobs[job_id] = job
    return job


def test_list_jobs_empty():
    client = TestClient(create_app())
    r = client.get("/api/jobs")
    assert r.status_code == 200
    assert r.json()["jobs"] == []


def test_save_job_copies_with_default_and_custom_names(tmp_path):
    from vipdftranslate.http_api import create_app as _create

    app = _create()
    _seed_done_job(app, tmp_path)
    dest = tmp_path / "Ban dich"
    dest.mkdir()
    client = TestClient(app)
    r = client.post(
        "/api/jobs/job1/save",
        json={
            "dest_dir": str(dest),
            "names": {
                "hop_dong.pdf": {
                    "mono": "hop_dong_thue.vi.pdf",
                    "dual": "hop_dong_thue.vi.dual.pdf",
                }
            },
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert len(body["saved"]) == 2
    names = {item["name"] for item in body["saved"]}
    assert names == {"hop_dong_thue.vi.pdf", "hop_dong_thue.vi.dual.pdf"}
    assert (dest / "hop_dong_thue.vi.pdf").read_bytes() == b"%PDF-mono"
    assert (dest / "hop_dong_thue.vi.dual.pdf").read_bytes() == b"%PDF-dual"


def test_save_job_renames_on_conflict(tmp_path):
    app = create_app()
    _seed_done_job(app, tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "hop_dong.vi.pdf").write_bytes(b"old")
    client = TestClient(app)
    r = client.post("/api/jobs/job1/save", json={"dest_dir": str(dest)})
    assert r.status_code == 200
    mono = next(item for item in r.json()["saved"] if item["variant"] == "mono")
    assert mono["action"] == "renamed"
    assert mono["name"] == "hop_dong.vi_2.pdf"
    assert (dest / "hop_dong.vi.pdf").read_bytes() == b"old"
    assert (dest / "hop_dong.vi_2.pdf").read_bytes() == b"%PDF-mono"


def test_save_job_overwrite(tmp_path):
    app = create_app()
    _seed_done_job(app, tmp_path)
    dest = tmp_path / "out"
    dest.mkdir()
    (dest / "hop_dong.vi.pdf").write_bytes(b"old")
    client = TestClient(app)
    r = client.post(
        "/api/jobs/job1/save", json={"dest_dir": str(dest), "overwrite": True}
    )
    assert r.status_code == 200
    mono = next(item for item in r.json()["saved"] if item["variant"] == "mono")
    assert mono["action"] == "overwritten"
    assert (dest / "hop_dong.vi.pdf").read_bytes() == b"%PDF-mono"


def test_save_job_copies_only_selected_variants(tmp_path):
    app = create_app()
    _seed_done_job(app, tmp_path, with_docx=True)
    dest = tmp_path / "selected"
    dest.mkdir()
    client = TestClient(app)
    r = client.post(
        "/api/jobs/job1/save",
        json={
            "dest_dir": str(dest),
            "names": {"hop_dong.pdf": {"docx": "hop_dong.vi.docx"}},
        },
    )
    assert r.status_code == 200
    assert [item["variant"] for item in r.json()["saved"]] == ["docx"]
    assert not (dest / "hop_dong.vi.pdf").exists()
    assert (dest / "hop_dong.vi.docx").read_bytes() == b"PK"


def test_save_failure_preserves_job_output(tmp_path, monkeypatch):
    import pytest
    from vipdftranslate import http_api

    app = create_app()
    job = _seed_done_job(app, tmp_path)
    source = job.results["hop_dong.pdf"]["mono"]
    dest = tmp_path / "readonly"
    dest.mkdir()

    def fail_copy(src, target):
        raise PermissionError("denied")

    monkeypatch.setattr(http_api.shutil, "copy2", fail_copy)
    with pytest.raises(ValueError, match="Không ghi được"):
        http_api.save_job_files(job, dest)
    assert source.read_bytes() == b"%PDF-mono"


def test_save_job_rejects_bad_filename_and_missing_dir(tmp_path):
    app = create_app()
    _seed_done_job(app, tmp_path)
    client = TestClient(app)
    missing = client.post(
        "/api/jobs/job1/save", json={"dest_dir": str(tmp_path / "no-such-dir")}
    )
    assert missing.status_code == 400
    bad = client.post(
        "/api/jobs/job1/save",
        json={
            "dest_dir": str(tmp_path),
            "names": {"hop_dong.pdf": {"mono": "..\\evil.pdf"}},
        },
    )
    assert bad.status_code == 400


def test_save_job_incomplete(tmp_path):
    app = create_app()
    from vipdftranslate.http_api import Job

    job = Job("x", tmp_path / "x")
    job.done = False
    app.state.jobs["x"] = job
    client = TestClient(app)
    r = client.post("/api/jobs/x/save", json={"dest_dir": str(tmp_path)})
    assert r.status_code == 409


def test_list_jobs_and_suggested_names(tmp_path):
    app = create_app()
    _seed_done_job(app, tmp_path)
    client = TestClient(app)
    listed = client.get("/api/jobs").json()["jobs"]
    assert len(listed) == 1
    assert listed[0]["job_id"] == "job1"
    assert listed[0]["has_results"] is True
    st = client.get("/api/jobs/job1").json()
    assert st["suggested_names"]["hop_dong.pdf"]["mono"] == "hop_dong.vi.pdf"
    assert st["suggested_names"]["hop_dong.pdf"]["dual"] == "hop_dong.vi.dual.pdf"


def test_download_inline_pdf(tmp_path):
    app = create_app()
    _seed_done_job(app, tmp_path)
    client = TestClient(app)
    r = client.get("/api/jobs/job1/download?variant=mono&inline=true")
    assert r.status_code == 200
    assert r.content == b"%PDF-mono"
    disp = r.headers.get("content-disposition", "").lower()
    assert "inline" in disp
    assert "hop_dong.vi.pdf" in disp


def test_open_path_ok_and_missing(tmp_path):
    app = create_app()
    client = TestClient(app)
    folder = tmp_path / "saved"
    folder.mkdir()
    ok = client.post("/api/open-path", json={"path": str(folder)})
    assert ok.status_code == 200
    assert ok.json()["opened"] is True
    missing = client.post("/api/open-path", json={"path": str(tmp_path / "nope")})
    assert missing.status_code == 400


def test_webui_workspace_and_save_markup():
    from pathlib import Path

    import vipdftranslate

    html = (Path(vipdftranslate.__file__).parent / "web" / "index.html").read_text(
        encoding="utf-8"
    )
    for token in (
        "save-panel",
        "Lưu vào thư mục",
        "settings-sheet",
        "history-list",
        "preview-frame",
        "rail-btn",
        "workspace-translate",
    ):
        assert token in html, token


def test_save_helpers_unit(tmp_path):
    from vipdftranslate.http_api import Job
    from vipdftranslate.http_api import _safe_filename
    from vipdftranslate.http_api import save_job_files
    from vipdftranslate.http_api import suggested_save_name

    assert suggested_save_name("a.pdf", "mono") == "a.vi.pdf"
    assert suggested_save_name("a.pdf", "dual") == "a.vi.dual.pdf"
    assert suggested_save_name("a.pdf", "docx") == "a.vi.docx"
    assert _safe_filename("hợp đồng.vi.pdf") == "hợp đồng.vi.pdf"
    try:
        _safe_filename("a/b.pdf")
        assert False, "expected invalid"
    except ValueError:
        pass

    job = Job("j", tmp_path / "j")
    src = job.uploads_dir / "a.pdf"
    src.write_bytes(b"%PDF")
    job.files = [src]
    mono = job.output_dir / "a.vi.mono.pdf"
    mono.write_bytes(b"%PDF-m")
    job.results["a.pdf"] = {"mono": mono}
    job.done = True
    dest = tmp_path / "out"
    dest.mkdir()
    saved = save_job_files(job, dest)
    assert saved[0]["name"] == "a.vi.pdf"
    assert (dest / "a.vi.pdf").read_bytes() == b"%PDF-m"
