import hashlib
import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from poker_hand_review import config as app_config
from poker_hand_review.models import GtoSuggestion
from poker_hand_review import web_server
from poker_hand_review.web_server import (
    _MAX_BODY_BYTES,
    N8ReviewHandler,
    WebServerConfig,
    _cache_path,
    _solve_target_path,
    analyze_data_payload,
    analyze_payload,
    list_data_files_payload,
)


def _config(root: Path, report_path: Path | None = None) -> WebServerConfig:
    return WebServerConfig(root, report_path, None, 120)


def test_shared_history_separates_formats(tmp_path: Path) -> None:
    shared = tmp_path / "private"
    (shared / "review").mkdir(parents=True)
    (tmp_path / "data").mkdir()
    (tmp_path / "data/shared-history.path").write_text(str(shared), encoding="utf8")
    data = b"Poker Hand #T1: Tournament #42"
    sha = hashlib.sha256(data).hexdigest()[:16]
    names = [f"{kind}-42-{sha}.txt" for kind in ("bounty", "regular")]
    for name in names:
        (shared / "review" / name).write_bytes(data)
    index = shared / "index.json"
    index.write_text(json.dumps({name: name.split("-")[0] for name in names}))
    cfg = _config(tmp_path)
    assert [f["format"] for f in list_data_files_payload(cfg)["files"]] == ["bounty", "regular"]
    with pytest.raises(ValueError, match="分開"):
        analyze_data_payload({"files": names}, cfg)
    (shared / "review" / names[0]).write_bytes(b"bad")
    with pytest.raises(ValueError, match="校驗"):
        list_data_files_payload(cfg)
    index.write_text('{"../unsafe.txt": "regular"}')
    with pytest.raises(ValueError):
        list_data_files_payload(cfg)


class _Headers:
    """Case-insensitive header lookup, like http.server's email.message.Message."""

    def __init__(self, data: dict[str, str]) -> None:
        self._data = {k.lower(): v for k, v in data.items()}

    def get(self, key: str, default: str | None = None) -> str | None:
        return self._data.get(key.lower(), default)


def _handler(
    headers: dict[str, str], body: bytes = b"", config: WebServerConfig | None = None
) -> N8ReviewHandler:
    handler = N8ReviewHandler.__new__(N8ReviewHandler)
    handler.headers = _Headers(headers)  # type: ignore[assignment]
    handler.rfile = io.BytesIO(body)  # type: ignore[assignment]
    handler.server_config = config or WebServerConfig(Path("."), None, None, 120)
    handler.sent: list[tuple[int, dict]] = []  # type: ignore[attr-defined]

    def _send_json(payload: dict, status: int = 200) -> None:
        handler.sent.append((status, payload))  # type: ignore[attr-defined]

    handler._send_json = _send_json  # type: ignore[assignment,method-assign]
    return handler


def test_guard_rejects_cross_origin_post() -> None:
    handler = _handler(
        {"host": "127.0.0.1:8765", "origin": "http://evil.example", "content-type": "application/json"}
    )
    assert handler._guard_local_request() is False
    assert handler.sent[-1][0] == 403  # type: ignore[attr-defined]


def test_guard_rejects_non_json_content_type() -> None:
    handler = _handler({"host": "127.0.0.1:8765", "content-type": "text/plain"})
    assert handler._guard_local_request() is False
    assert handler.sent[-1][0] == 415  # type: ignore[attr-defined]


def test_guard_rejects_foreign_host() -> None:
    handler = _handler({"host": "attacker.example", "content-type": "application/json"})
    assert handler._guard_local_request() is False
    assert handler.sent[-1][0] == 403  # type: ignore[attr-defined]


def test_guard_allows_loopback_json_request() -> None:
    handler = _handler({"host": "localhost:8765", "content-type": "application/json"})
    assert handler._guard_local_request() is True


def test_read_json_rejects_oversized_body() -> None:
    handler = _handler({"content-length": str(_MAX_BODY_BYTES + 1)})
    with pytest.raises(ValueError, match="too large"):
        handler._read_json()


def test_analyze_ignores_request_supplied_solver_path(tmp_path: Path) -> None:
    # A request asks for the solver backend and supplies its own path, but the
    # server was not started with --solver-path. The request path must be
    # ignored (not executed), so this errors instead of running anything.
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    config = _config(tmp_path)  # solver_path is None
    with pytest.raises(ValueError, match="--solver-path"):
        analyze_payload(
            {
                "postflop": "solver",
                "solver_path": str(tmp_path / "evil.exe"),
                "sources": [{"filename": "hand.txt", "text": sample}],
            },
            config,
        )


def test_analyze_data_payload_returns_one_report_per_file(tmp_path: Path) -> None:
    root = tmp_path
    data_dir = root / "data"
    data_dir.mkdir()
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    (data_dir / "first.txt").write_text(sample, encoding="utf-8")
    (data_dir / "second.txt").write_text(sample, encoding="utf-8")

    result = analyze_data_payload({"postflop": "equity"}, _config(root))

    reports = result["reports"]
    assert [report["hands"][0]["source_file"] for report in reports] == ["first.txt", "second.txt"]
    assert [len(report["hands"]) for report in reports] == [2, 2]
    assert all(report["from_cache"] is False for report in reports)


def test_list_data_files_payload_lists_project_data_txt_files(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "b.txt").write_text("Poker Hand #B", encoding="utf-8")
    (data_dir / "a.txt").write_text("Poker Hand #A", encoding="utf-8")
    (data_dir / "ignore.json").write_text("{}", encoding="utf-8")

    result = list_data_files_payload(_config(tmp_path))

    assert result["files"] == [
        {"name": "a.txt", "size": 13, "hand_count": 1},
        {"name": "b.txt", "size": 13, "hand_count": 1},
    ]


def test_analyze_data_payload_reads_selected_data_files_only(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    (data_dir / "selected.txt").write_text(sample, encoding="utf-8")
    (data_dir / "other.txt").write_text(sample, encoding="utf-8")

    result = analyze_data_payload(
        {"postflop": "equity", "files": ["selected.txt"]},
        _config(tmp_path),
    )

    reports = result["reports"]
    assert len(reports) == 1
    assert {hand["source_file"] for hand in reports[0]["hands"]} == {"selected.txt"}


def test_analyze_data_payload_reuses_cache_until_source_changes(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    target = data_dir / "hand.txt"
    target.write_text(sample, encoding="utf-8")
    config = _config(tmp_path)

    first = analyze_data_payload({"postflop": "equity"}, config)
    assert first["reports"][0]["from_cache"] is False
    assert _cache_path(config, "hand.txt").exists()

    # Second analysis of the unchanged file is served straight from cache.
    second = analyze_data_payload({"postflop": "equity"}, config)
    assert second["reports"][0]["from_cache"] is True

    # refresh=True forces a re-analysis even when the cache is valid.
    refreshed = analyze_data_payload({"postflop": "equity", "refresh": True}, config)
    assert refreshed["reports"][0]["from_cache"] is False

    # Editing the file invalidates the cache by content hash.
    target.write_text(sample + sample, encoding="utf-8")
    changed = analyze_data_payload({"postflop": "equity"}, config)
    assert changed["reports"][0]["from_cache"] is False


def test_solve_target_path_prefers_source_file_cache(tmp_path: Path) -> None:
    report_path = tmp_path / "report.json"
    report_path.write_text("{}", encoding="utf-8")
    config = _config(tmp_path, report_path)

    # No cache file yet: fall back to the --report path.
    assert _solve_target_path({"source_file": "hand.txt"}, config) == report_path

    cache_file = _cache_path(config, "hand.txt")
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text("{}", encoding="utf-8")

    # Once the per-file cache exists, solver results target it.
    assert _solve_target_path({"source_file": "hand.txt"}, config) == cache_file
    # Without a source_file the --report path is still used.
    assert _solve_target_path({}, config) == report_path


@pytest.mark.parametrize("change", ["adapter", "environment", "timeout"])
def test_analysis_cache_separates_backends(tmp_path: Path, monkeypatch, change) -> None:
    adapter = tmp_path / "adapter.exe"
    adapter.write_bytes(b"test adapter, never executed")
    config = WebServerConfig(tmp_path, None, adapter, 120)
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    payload = {"filename": "hand.txt", "text": sample, "postflop": "equity"}

    class FakeBackend:
        def __init__(self, source):
            self.source = source

        def evaluate(self, node):
            return GtoSuggestion(actions=(("call", 1.0),), best_action="call", source=self.source)

    monkeypatch.setattr(web_server, "get_backend", lambda name, **kwargs: FakeBackend(name))
    analyze_payload(payload, config)
    switched = analyze_payload({**payload, "postflop": "solver"}, config)["reports"][0]

    assert switched["from_cache"] is False
    assert any(
        decision["suggestion"]["source"] == "solver"
        for hand in switched["hand_evals"]
        for decision in hand["decisions"]
    )
    assert analyze_payload({**payload, "postflop": "solver"}, config)["reports"][0]["from_cache"]

    if change == "adapter":
        adapter.write_bytes(b"updated adapter")
    elif change == "environment":
        monkeypatch.setenv("PHR_SOLVER_ACCURACY", "0.123")
    else:
        config.solver_timeout_sec = 60
    assert not analyze_payload({**payload, "postflop": "solver"}, config)["reports"][0]["from_cache"]


@pytest.mark.parametrize("change", ["samples", "charts", "version", "schema"])
def test_analysis_cache_invalidates_changed_inputs(tmp_path: Path, monkeypatch, change) -> None:
    # Cache behavior does not depend on Monte Carlo accuracy.
    monkeypatch.setattr(app_config, "DEFAULT", replace(app_config.DEFAULT, mc_samples=1))
    charts = tmp_path / "charts"
    charts.mkdir()
    chart = charts / "cache-test.json"
    chart.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(web_server.preflop_charts, "CHART_DIR", charts)
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    config = _config(tmp_path)
    payload = {"filename": "hand.txt", "text": sample, "postflop": "equity"}
    analyze_payload(payload, config)
    assert analyze_payload(payload, config)["reports"][0]["from_cache"] is True

    if change == "samples":
        monkeypatch.setattr(app_config, "DEFAULT", replace(app_config.DEFAULT, mc_samples=2))
    elif change == "charts":
        chart.write_text('{"version": 2}', encoding="utf-8")
    elif change == "version":
        monkeypatch.setattr(web_server, "ANALYSIS_VERSION", "changed")
    else:
        path = _cache_path(config, "hand.txt")
        cache = json.loads(path.read_text(encoding="utf-8"))
        cache["_cache"]["schema"] = "old"
        path.write_text(json.dumps(cache), encoding="utf-8")

    assert analyze_payload(payload, config)["reports"][0]["from_cache"] is False


def test_solver_request_cannot_bypass_configuration_with_equity_cache(tmp_path: Path) -> None:
    sample = Path("data/sample.txt").read_text(encoding="utf-8")
    payload = {"filename": "hand.txt", "text": sample, "postflop": "equity"}
    config = _config(tmp_path)
    analyze_payload(payload, config)

    with pytest.raises(ValueError, match="--solver-path"):
        analyze_payload({**payload, "postflop": "solver"}, config)


def test_analyze_data_payload_rejects_data_file_path_traversal(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()

    with pytest.raises(ValueError, match="invalid data file"):
        analyze_data_payload({"files": ["../outside.txt"]}, _config(tmp_path))


def test_analyze_data_payload_rejects_empty_data_folder(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()

    with pytest.raises(ValueError, match="data 資料夾沒有 .txt"):
        analyze_data_payload({}, _config(tmp_path))
