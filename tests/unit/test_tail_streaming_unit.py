"""Unit tests for Task 4.3 backward-seeking tail_lines and streaming log readers."""

from __future__ import annotations

import json
from pathlib import Path

from phasekit import agent, config as config_module, lessons, loopguard, plan, streams, usage


def test_tail_lines_parity_small_empty_crlf_and_boms(tmp_path: Path) -> None:
    cases: list[tuple[str, bytes]] = [
        ("empty.log", b""),
        ("single_no_nl.log", b"only-line"),
        ("single_nl.log", b"only-line\n"),
        ("blank_nl.log", b"\n"),
        ("double_nl.log", b"first\n\n"),
        ("crlf_no_trailing.log", b"alpha\r\nbeta\r\ngamma"),
        ("crlf_trailing.log", b"alpha\r\nbeta\r\ngamma\r\n"),
        ("bare_cr.log", b"one\rtwo\rthree\r"),
        ("utf8_bom.log", b"\xef\xbb\xbfline1\nline2\nline3\n"),
        ("utf16_bom.log", "line1\r\nline2\r\nline3\r\n".encode("utf-16")),
    ]
    for name, raw in cases:
        p = tmp_path / name
        p.write_bytes(raw)
        expected_all = plan.read_lines(p)
        assert plan.tail_lines(p, 0) == []
        for count in (1, 2, 3, 50):
            assert plan.tail_lines(p, count) == expected_all[-count:], f"{name} count={count}"


def test_tail_lines_parity_over_1mb_with_multibyte_utf8_across_chunk_boundaries(tmp_path: Path) -> None:
    big = tmp_path / "huge.log"
    # Build >1.2 MB using 2-byte ('é'), 3-byte ('—'), and 4-byte ('😀') UTF-8 characters with odd
    # byte lengths so sequences repeatedly straddle 65,536-byte chunk boundaries and CRLF endings.
    lines_bytes: list[bytes] = []
    total = 0
    idx = 0
    while total < 1_250_000:
        line = f"row-{idx:05d} café — 😀 {'x' * (idx % 17 + 23)}\r\n".encode()
        lines_bytes.append(line)
        total += len(line)
        idx += 1
    # Also place a line ending right near a 65536 boundary so the final chunk starts mid-sequence.
    tail_line = ("tail-final — 😀 café\r\n").encode()
    lines_bytes.append(tail_line)
    big.write_bytes(b"".join(lines_bytes))
    assert big.stat().st_size > 1_048_576

    expected = plan.read_lines(big)
    for count in (1, 2, 5, 200, 1500, 5000):
        assert plan.tail_lines(big, count) == expected[-count:], f"mismatch for count={count}"


def test_tail_callers_and_streaming_readers_avoid_read_lines(tmp_path: Path, monkeypatch) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    log_file = log_dir / "phase-A.1-20260610-120000.log"

    def j(obj: object) -> str:
        return json.dumps(obj, separators=(",", ":"))

    rows = [
        "[phasekit] account main",
        j({"type": "system", "subtype": "init", "timestamp": "2026-06-10T12:00:00Z"}),
        j({
            "type": "assistant",
            "request_id": "req-1",
            "timestamp": "2026-06-10T12:01:00Z",
            "message": {
                "usage": {
                    "input_tokens": 100,
                    "cache_creation_input_tokens": 20,
                    "cache_read_input_tokens": 50,
                    "output_tokens": 10,
                }
            },
        }),
        j({
            "type": "rate_limit_event",
            "rate_limit_info": {
                "rateLimitType": "five_hour",
                "status": "allowed",
                "resetsAt": 1781100000,
                "utilization": 0.42,
            },
        }),
        j({"type": "system", "subtype": "compact_boundary"}),
        j({
            "type": "result",
            "total_cost_usd": 0.12,
            "timestamp": "2026-06-10T12:02:00Z",
            "usage": {
                "input_tokens": 100,
                "cache_creation_input_tokens": 20,
                "cache_read_input_tokens": 50,
                "output_tokens": 10,
            },
        }),
    ]
    log_file.write_bytes(b"\xef\xbb\xbf" + ("\r\n".join(rows) + "\r\n").encode())

    def forbid_read_lines(*_a, **_k):
        raise AssertionError("read_lines should not be called for UTF-8 tail or streaming log scans")

    monkeypatch.setattr(plan, "read_lines", forbid_read_lines)
    monkeypatch.setattr(streams, "read_lines", forbid_read_lines)

    assert len(agent._tail(str(log_file), 3)) == 3
    assert len(lessons._log_tail(log_file, 3).splitlines()) == 3

    tail_spend = usage.log_spend(str(log_file), tail_lines=4)
    assert tail_spend.requests == 1
    assert abs(tail_spend.usd - 0.12) < 1e-9

    full_spend = usage.log_spend(str(log_file))
    assert full_spend.requests == 1
    assert abs(full_spend.usd - 0.12) < 1e-9

    readings = usage.read_log_readings(str(log_file))
    assert len(readings) == 1
    assert readings[0].account == "main"
    assert abs(readings[0].pct - 0.42) < 1e-9

    parsed = usage.read_log_usage(str(log_file))
    assert len(parsed["requests"]) == 1
    assert len(parsed["limits"]) == 1
    assert abs(parsed["usd"] - 0.12) < 1e-9

    comp = loopguard.compaction_summary(str(log_dir))
    assert comp["A.1"].compactions == 1

    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path),
        code_dir=str(tmp_path),
        log_dir=str(log_dir),
    )
    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)
    assert streams.invoke_logs(cfg) == 0
    assert any("phase-A.1-20260610-120000.log" in line for line in said)
