import io
import logging
import os
import re
import subprocess
import sys
import threading

import pytest
from pypdf import PdfReader

from pagedrop import cli

HTML = """<html><head><title>Quarterly</title></head><body>
<h1>Quarterly report</h1>
<p>{}</p>
</body></html>""".format("Some substantial body text that will fill a page or two. " * 400)


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "report.html"
    path.write_text(HTML, encoding="utf-8")
    return path


def run(tmp_path, argv):
    return cli.main([str(arg) for arg in argv], prog="wkhtmltopdf")


def test_version_exits_zero(capsys):
    assert cli.main(["--version"], prog="wkhtmltopdf") == 0
    out = capsys.readouterr().out
    assert re.match(r"wkhtmltopdf 0\.2\.0 \(pagedrop shim, engine xhtml2pdf \d+\.\d+", out.strip())


def test_help_exits_zero_and_looks_like_wkhtmltopdf(capsys):
    assert cli.main(["--help"], prog="wkhtmltopdf") == 0
    out = capsys.readouterr().out
    assert out.startswith("Name\n  wkhtmltopdf - convert HTML documents to PDF")
    for heading in ("Synopsis", "Description", "Global Options:", "Outline Options:",
                    "Page Options:", "Headers And Footer Options:", "Exit codes:"):
        assert heading in out
    assert "--header-spacing <real>" in out


def test_unknown_flag_is_refused(tmp_path, source, capsys):
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--nonsense-flag"]) == 1
    assert "unrecognized option 'nonsense-flag'" in capsys.readouterr().err


def test_option_needing_a_value_is_refused(tmp_path, source, capsys):
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--page-size"]) == 1
    assert "requires a value" in capsys.readouterr().err


def test_missing_arguments_is_refused(capsys):
    assert cli.main([], prog="wkhtmltopdf") == 1
    assert "missing <input> and <output>" in capsys.readouterr().err


def test_unsupported_option_explains_itself(tmp_path, source, capsys):
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--javascript-delay", "500"]) == 1
    assert "no JavaScript" in capsys.readouterr().err


def test_missing_input_file_is_refused(tmp_path, capsys):
    assert run(tmp_path, [tmp_path / "gone.html", tmp_path / "out.pdf"]) == 1
    assert "cannot read" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["--outline-depth", "deep"],
    ["--outline-depth", "2.5"],
    ["--header-font-size", "big"],
    ["--footer-font-size", "huge"],
    ["--header-font-size", "nan"],
    ["--header-font-size", "1e309"],
    ["--footer-font-size", "inf"],
    ["--footer-font-size=-inf"],
])
def test_a_number_flag_that_is_not_a_number_is_refused_without_a_trace(tmp_path, source, capsys, argv):
    target = tmp_path / "out.pdf"
    assert run(tmp_path, [source, target, *argv]) == 1
    err = capsys.readouterr().err

    option = argv[0].split("=", 1)[0]
    assert f"option '{option}' takes" in err
    assert "Traceback" not in err
    assert not target.exists()


def test_conversion_writes_a_pdf(tmp_path, source):
    target = tmp_path / "out.pdf"
    assert run(tmp_path, [source, target]) == 0
    data = target.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(data) > 1000
    assert len(PdfReader(io.BytesIO(data)).pages) > 1


def test_output_directory_is_created(tmp_path, source):
    target = tmp_path / "dist" / "deep" / "out.pdf"
    assert run(tmp_path, [source, target]) == 0
    assert target.stat().st_size > 0


def test_degraded_variable_is_reported(tmp_path, source, capsys):
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--footer-center", "[section]"]) == 0
    assert "[section]" in capsys.readouterr().err


def test_quiet_silences_the_degraded_note(tmp_path, source, capsys):
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--quiet", "--footer-center", "[section]"]) == 0
    assert capsys.readouterr().err == ""


def test_log_path_collects_the_notes(tmp_path, source):
    log = tmp_path / "convert.log"
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--log-path", str(log)]) == 0
    assert log.exists()


def test_log_level_sets_the_verbosity_of_the_engine_log(tmp_path, source, capsys):
    logger = logging.getLogger("xhtml2pdf")
    try:
        assert run(tmp_path, [source, tmp_path / "out.pdf", "--log-level", "info"]) == 0
        assert logger.level == logging.INFO
        logger.info("engine says hello")
        assert "engine says hello" in capsys.readouterr().err
    finally:
        logger.setLevel(logging.NOTSET)


def test_log_level_none_keeps_the_engine_quiet(tmp_path, source, capsys):
    logger = logging.getLogger("xhtml2pdf")
    try:
        assert run(tmp_path, [source, tmp_path / "out.pdf", "--log-level", "none"]) == 0
        logger.error("the engine complains")
        assert capsys.readouterr().err == ""
    finally:
        logger.setLevel(logging.NOTSET)


def test_unknown_log_level_is_refused(tmp_path, source, capsys):
    assert run(tmp_path, [source, tmp_path / "out.pdf", "--log-level", "chatty"]) == 1
    assert "unknown log level 'chatty'" in capsys.readouterr().err


def test_options_file_hash_reaches_the_rendered_page(tmp_path, source):
    opts = tmp_path / "opts.txt"
    opts.write_text('# the total is printed in the footer\n--footer-center "Total # 5"\n',
                    encoding="utf-8")
    target = tmp_path / "out.pdf"
    assert run(tmp_path, ["--options-file", opts, source, target]) == 0
    text = "".join(page.extract_text() or "" for page in PdfReader(str(target)).pages)
    assert "Total # 5" in text


def test_unknown_encoding_exits_2(tmp_path, source, capsys):
    target = tmp_path / "out.pdf"
    assert run(tmp_path, [source, target, "--encoding", "not-a-codec"]) == 2
    err = capsys.readouterr().err
    assert "unknown encoding 'not-a-codec'" in err
    assert "Traceback" not in err
    assert not target.exists()


def test_empty_encoding_exits_2(tmp_path, source, capsys):
    target = tmp_path / "out.pdf"
    assert run(tmp_path, [source, target, "--encoding", ""]) == 2
    err = capsys.readouterr().err
    assert "unknown encoding ''" in err
    assert "Traceback" not in err
    assert not target.exists()


def test_valid_encoding_exits_0(tmp_path, capsys):
    page = tmp_path / "latin.html"
    page.write_bytes("<html><body><p>Grüße, naïf</p></body></html>".encode("windows-1252"))
    target = tmp_path / "out.pdf"
    assert run(tmp_path, [page, target, "--encoding", "windows-1252"]) == 0
    assert target.exists() and target.stat().st_size > 0
    assert capsys.readouterr().err == ""


def test_meta_charset_windows_1252_still_renders(tmp_path, capsys):
    page = tmp_path / "meta.html"
    page.write_bytes(
        '<html><head><meta charset="windows-1252"><title>Test</title></head>'
        '<body><p>Grüße, naïf</p></body></html>'.encode("windows-1252")
    )
    target = tmp_path / "out.pdf"
    assert run(tmp_path, [page, target]) == 0
    assert target.exists() and target.stat().st_size > 0
    assert capsys.readouterr().err == ""
    text = "".join(page_obj.extract_text() or "" for page_obj in PdfReader(str(target)).pages)
    assert "Grüße" in text
    assert "naïf" in text


def test_output_missing_parent_exits_cleanly(tmp_path, source, capsys):
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("a regular file where a directory is needed")
    target = blocker / "nested" / "out.pdf"
    assert run(tmp_path, [source, target]) == 2
    err = capsys.readouterr().err
    assert "cannot write output" in err
    assert str(target) in err
    assert "Traceback" not in err
    assert not target.exists()


def test_output_path_is_a_directory_exits_cleanly(tmp_path, source, capsys):
    target = tmp_path / "out.pdf"
    target.mkdir()
    assert run(tmp_path, [source, target]) == 2
    err = capsys.readouterr().err
    assert "cannot write output" in err
    assert str(target) in err
    assert "Traceback" not in err
    assert target.is_dir() and not target.is_file()


def test_output_unwritable_location_exits_cleanly(tmp_path, source, capsys):
    if os.geteuid() == 0:
        pytest.skip("root bypasses permission bits: a directory cannot be made unwritable")
    readonly = tmp_path / "readonly"
    readonly.mkdir()
    readonly.chmod(0o555)
    target = readonly / "out.pdf"
    try:
        assert run(tmp_path, [source, target]) == 2
        err = capsys.readouterr().err
        assert "cannot write output" in err
        assert str(target) in err
        assert "Traceback" not in err
    finally:
        readonly.chmod(0o755)
    assert not target.exists()


def test_valid_output_still_writes_pdf(tmp_path, source, capsys):
    target = tmp_path / "fresh" / "nested" / "out.pdf"
    assert run(tmp_path, [source, target]) == 0
    err = capsys.readouterr().err
    assert "Traceback" not in err
    data = target.read_bytes()
    assert data.startswith(b"%PDF")
    assert len(data) > 1000


def test_broken_pipe_exits_quietly_with_sigpipe_code(tmp_path):
    # More than a pipe buffer of PDF bytes, so the write meets EPIPE once the
    # consumer closes after its first read.
    page = tmp_path / "large.html"
    page.write_text(
        "<html><body>" + "".join(
            f"<p>Paragraph {i}: the quick brown fox jumps over the lazy dog. Padding text for a large PDF.</p>"
            for i in range(6000)
        ) + "</body></html>",
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "pagedrop", str(page), "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    # A watchdog also bounds the first read, which has no timeout of its own.
    watchdog = threading.Timer(60, proc.kill)
    watchdog.start()
    try:
        assert proc.stdout is not None
        proc.stdout.read(100)
        proc.stdout.close()
        _, err = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        pytest.fail("pagedrop hung when its stdout consumer closed early")
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 141
    text = err.decode("utf-8", errors="replace")
    assert "BrokenPipeError" not in text
    assert "Traceback" not in text
    assert "Exception ignored" not in text


def test_small_text_broken_pipe_exits_quietly_with_sigpipe_code():
    # Small buffered text fits in the pipe buffer, so without an explicit
    # flush the pipe error only shows up at the interpreter's shutdown flush.
    proc = subprocess.Popen(
        [sys.executable, "-m", "pagedrop", "--version"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    watchdog = threading.Timer(60, proc.kill)
    watchdog.start()
    try:
        assert proc.stdout is not None
        proc.stdout.close()  # close before reading any bytes
        _, err = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        pytest.fail("pagedrop hung when its stdout consumer closed early")
    finally:
        watchdog.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 141
    text = err.decode("utf-8", errors="replace")
    assert "BrokenPipeError" not in text
    assert "Traceback" not in text
    assert "Exception ignored" not in text


def test_broken_pipe_handler_tolerates_stdout_without_a_fd(monkeypatch):
    class Pipe(io.StringIO):
        def flush(self):
            raise BrokenPipeError(32, "Broken pipe")

    monkeypatch.setattr(sys, "stdout", Pipe())
    assert cli.main(["--version"], prog="wkhtmltopdf") == 141
