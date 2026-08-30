"""Unit tests for WebUI JSON-safety helpers (http_api)."""

from pathlib import Path

from vipdftranslate.http_api import Job
from vipdftranslate.http_api import _finish_event_safe
from vipdftranslate.http_api import _json_safe
from vipdftranslate.http_api import _results_safe


class TestFinishEventSafe:
    def test_none_translate_result_passthrough(self):
        event = {"type": "finish", "translate_result": None}
        assert _finish_event_safe(event) is event

    def test_translate_result_converted_to_plain_dict(self):
        class FakeResult:
            mono_pdf_path = Path("output/test.vi.mono.pdf")
            dual_pdf_path = Path("output/test.vi.dual.pdf")
            no_watermark_mono_pdf_path = Path("output/test.vi.mono.pdf")
            no_watermark_dual_pdf_path = Path("output/test.vi.dual.pdf")
            auto_extracted_glossary_path = Path("output/glossary.csv")
            total_seconds = 24.05
            peak_memory_usage = 2142
            total_valid_character_count = 90
            total_valid_text_token_count = 21

        out = _finish_event_safe({"type": "finish", "translate_result": FakeResult()})
        safe = out["translate_result"]
        assert safe["mono_pdf_path"] == str(Path("output/test.vi.mono.pdf"))
        assert safe["auto_extracted_glossary_path"] == str(Path("output/glossary.csv"))
        assert safe["total_seconds"] == 24.05
        import json

        json.dumps(out)  # must not raise

    def test_missing_attributes_become_none(self):
        class SparseResult:
            mono_pdf_path = None
            total_seconds = 1.0

        out = _finish_event_safe({"type": "finish", "translate_result": SparseResult()})
        assert out["translate_result"]["dual_pdf_path"] is None
        assert out["translate_result"]["mono_pdf_path"] is None


class TestCollectResults:
    def test_finds_no_watermark_names(self, tmp_path: Path):
        job = Job("j1", tmp_path / "job")
        src = job.uploads_dir / "Windows OS.pdf"
        src.write_bytes(b"%PDF")
        job.files = [src]
        mono = job.output_dir / "Windows OS.no_watermark.vi.mono.pdf"
        dual = job.output_dir / "Windows OS.no_watermark.vi.dual.pdf"
        mono.write_bytes(b"%PDF-mono")
        dual.write_bytes(b"%PDF-dual")
        job.collect_results()
        assert job.results[src.name]["mono"] == mono
        assert job.results[src.name]["dual"] == dual

    def test_finds_docx(self, tmp_path: Path):
        job = Job("j1", tmp_path / "job")
        src = job.uploads_dir / "Windows OS.pdf"
        src.write_bytes(b"%PDF")
        job.files = [src]
        docx = job.output_dir / "Windows OS.vi.docx"
        docx.write_bytes(b"PK")
        job.collect_results()
        assert job.results[src.name]["docx"] == docx

    def test_does_not_overwrite_existing(self, tmp_path: Path):
        job = Job("j1", tmp_path / "job")
        src = job.uploads_dir / "a.pdf"
        src.write_bytes(b"%PDF")
        job.files = [src]
        kept = job.output_dir / "kept.vi.mono.pdf"
        kept.write_bytes(b"%PDF")
        job.results[src.name] = {"mono": kept}
        (job.output_dir / "a.vi.mono.pdf").write_bytes(b"%PDF-other")
        job.collect_results()
        assert job.results[src.name]["mono"] == kept


class TestResultsSafe:
    def test_basic_result_conversion(self):
        raw = {"a.pdf": {"mono": Path("out/a.vi.mono.pdf"), "dual": Path("out/a.vi.dual.pdf")}}
        safe = _results_safe(raw)
        assert safe["a.pdf"]["mono"] == str(Path("out/a.vi.mono.pdf"))
        assert isinstance(safe["a.pdf"]["dual"], str)


class TestJsonSafe:
    def test_path_and_nested(self):
        import json

        payload = {"p": Path("a/b.pdf"), "n": 1, "inner": {"x": Path("c")}}
        out = _json_safe(payload)
        json.dumps(out)
        assert out["p"].endswith("b.pdf")
        assert out["inner"]["x"].endswith("c")

    def test_object_becomes_str(self):
        import json

        class Blob:
            pass

        out = _json_safe({"obj": Blob()})
        json.dumps(out)
        assert isinstance(out["obj"], str)

    def test_numpy_like_scalars_become_python_numbers(self):
        class Num:
            def __init__(self, value):
                self._value = value

            def item(self):
                return self._value

        out = _json_safe({"overall_progress": Num(12.4), "n": Num(3)})
        assert out["overall_progress"] == 12.4
        assert out["n"] == 3
        import json

        json.dumps(out)


class TestJobProgressSnapshot:
    def test_stores_stage_for_status_poll(self, tmp_path):
        import asyncio

        from vipdftranslate.http_api import Job

        job = Job("abc", tmp_path)

        async def go():
            await job.emit("file_start", {"name": "a.pdf", "pages": 4})
            await job.emit(
                "event",
                {
                    "type": "progress_update",
                    "stage": "Translate Paragraphs",
                    "stage_current": 3,
                    "stage_total": 10,
                    "overall_progress": 41.7,
                },
            )

        asyncio.run(go())
        assert job.current_file == "a.pdf"
        assert job.progress == 41
        assert job.progress_detail["stage"] == "Translate Paragraphs"
        assert job.progress_detail["stage_current"] == 3
        assert job.last_event_at >= job.created


class TestSelfSignedCert:
    def test_cert_generation_and_reuse(self, tmp_path):
        from vipdftranslate.http_api import _ensure_self_signed_cert

        cert_dir = tmp_path / "certs"
        cert_file, key_file = _ensure_self_signed_cert(cert_dir)
        assert cert_file.exists() and key_file.exists()
        pem = cert_file.read_bytes()
        assert b"BEGIN CERTIFICATE" in pem
        key = key_file.read_bytes()
        assert b"PRIVATE KEY" in key
        again, _ = _ensure_self_signed_cert(cert_dir)
        assert again == cert_file  # reused, not regenerated


def test_trust_cert_windows_removed():
    import vipdftranslate.http_api as api

    assert not hasattr(api, "_trust_cert_windows")


class TestProbeOllama:
    def test_missing_path(self, tmp_path):
        from vipdftranslate.http_api import probe_ollama

        missing = tmp_path / "no-such-ollama.exe"
        out = probe_ollama("http://localhost:11434", path=str(missing))
        assert out["ok"] is False
        assert "PATH không tồn tại" in out["error"]

    def test_tags_ok(self, monkeypatch):
        from vipdftranslate import http_api

        class FakeResp:
            status_code = 200
            content = b'{"models":[{"name":"gemma2:latest"}]}'

            def raise_for_status(self):
                return None

            def json(self):
                return {"models": [{"name": "gemma2:latest"}]}

        class FakeClient:
            def __init__(self, timeout=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url):
                assert url.endswith("/api/tags")
                return FakeResp()

        monkeypatch.setattr(http_api.httpx, "Client", FakeClient)
        out = http_api.probe_ollama("http://127.0.0.1:11434", model="gemma2")
        assert out["ok"] is True
        assert "gemma2:latest" in out["models"]

    def test_connect_error(self, monkeypatch):
        from vipdftranslate import http_api

        class FakeClient:
            def __init__(self, timeout=None):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def get(self, url):
                req = http_api.httpx.Request("GET", url)
                raise http_api.httpx.ConnectError("refused", request=req)

        monkeypatch.setattr(http_api.httpx, "Client", FakeClient)
        out = http_api.probe_ollama("http://127.0.0.1:11434")
        assert out["ok"] is False
        assert "Không kết nối được" in out["error"]


class TestProbeOpenai:
    def test_requires_key(self):
        from vipdftranslate.http_api import probe_openai

        out = probe_openai("", "")
        assert out["ok"] is False
        assert "API key" in out["error"]


class TestFindOllamaExe:
    def test_finds_in_folder(self, tmp_path):
        from vipdftranslate.http_api import _find_ollama_exe

        exe = tmp_path / "ollama.exe"
        exe.write_bytes(b"x")
        assert _find_ollama_exe(tmp_path) == exe

    def test_finds_in_bin(self, tmp_path):
        from vipdftranslate.http_api import _find_ollama_exe

        (tmp_path / "bin").mkdir()
        exe = tmp_path / "bin" / "ollama.exe"
        exe.write_bytes(b"x")
        assert _find_ollama_exe(tmp_path) == exe