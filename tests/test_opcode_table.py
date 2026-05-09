import json
from collections import Counter
from pathlib import Path

from src.metadata import write_samples_csv
from src.opcode.table import (
    build_top_opcode_rows,
    collect_opcode_counters_from_metadata,
    collect_opcode_counters_from_scan_results,
    format_markdown_table,
)


def test_collect_opcode_counters_from_metadata(tmp_path: Path):
    (tmp_path / "data/interim/opcodes").mkdir(parents=True)
    (tmp_path / "metadata").mkdir()
    (tmp_path / "data/interim/opcodes/benign.txt").write_text("ECHO RETURN ECHO", encoding="utf-8")
    (tmp_path / "data/interim/opcodes/malicious.txt").write_text("INIT_FCALL DO_ICALL INIT_FCALL", encoding="utf-8")

    write_samples_csv(
        tmp_path / "metadata/samples.csv",
        [
            {
                "sample_id": "benign",
                "label": "0",
                "source": "test",
                "path_opcode": "data/interim/opcodes/benign.txt",
            },
            {
                "sample_id": "malicious",
                "label": "1",
                "source": "test",
                "path_opcode": "data/interim/opcodes/malicious.txt",
            },
        ],
    )

    cfg = {"project_root": str(tmp_path), "paths": {"metadata_csv": "metadata/samples.csv"}}
    counters, sample_counts = collect_opcode_counters_from_metadata(cfg)

    assert sample_counts == {"normal": 1, "malicious": 1}
    assert counters["normal"].most_common(1) == [("ECHO", 2)]
    assert counters["malicious"].most_common(1) == [("INIT_FCALL", 2)]


def test_collect_opcode_counters_from_scan_results(tmp_path: Path):
    scan_results = tmp_path / "scan_results.json"
    scan_results.write_text(
        json.dumps(
            {
                "results": [
                    {"verdict": "allow", "opcodes": ["ECHO", "RETURN"]},
                    {"verdict": "block", "opcodes": ["INIT_FCALL", "DO_ICALL"]},
                ]
            }
        ),
        encoding="utf-8",
    )

    counters, sample_counts = collect_opcode_counters_from_scan_results(scan_results)

    assert sample_counts == {"normal": 1, "malicious": 1}
    assert counters["normal"]["ECHO"] == 1
    assert counters["malicious"]["DO_ICALL"] == 1


def test_build_and_format_top_opcode_rows():
    rows = build_top_opcode_rows(
        {
            "normal": Counter({"ECHO": 2, "RETURN": 1}),
            "malicious": Counter({"INIT_FCALL": 3, "DO_ICALL": 2}),
        },
        top_n=2,
    )

    table = format_markdown_table(rows)

    assert "| 1 | ECHO (2) | INIT_FCALL (3) |" in table
    assert "| 2 | RETURN (1) | DO_ICALL (2) |" in table
