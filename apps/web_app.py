from __future__ import annotations

import argparse
import time
from dataclasses import asdict
from pathlib import Path

from flask import Flask, jsonify, render_template, request
from werkzeug.utils import secure_filename

from src.inference.service import EDRNInferenceService
from src.utils import ensure_dir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Web UI for PHP upload scanning with EDRN.")
    parser.add_argument("--ckpt", type=Path, required=True, help="Path to trained EDRN checkpoint.")
    parser.add_argument("--w2v-model", type=Path, default=Path("data/processed/word2vec.model"))
    parser.add_argument("--config", type=Path, default=Path("configs/pipeline.yaml"))
    parser.add_argument("--storage-dir", type=Path, default=Path("web_runtime"))
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--device", type=str, default="auto", choices=["auto", "cpu", "cuda"])
    return parser.parse_args()


def create_app(service: EDRNInferenceService) -> Flask:
    project_root = Path(__file__).resolve().parents[1]
    app = Flask(__name__, template_folder=str(project_root / "templates"))
    app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
    full_pipeline_mode = "paper_vld_astsm"

    @app.get("/")
    def index():
        return render_template(
            "upload.html",
            report=None,
            threshold=service.threshold,
        )

    @app.post("/scan")
    def scan():
        uploads = request.files.getlist("php_files")
        if not uploads:
            single = request.files.get("php_file")
            if single is not None:
                uploads = [single]
        pasted_php = (request.form.get("php_content") or "").strip()
        pasted_name = secure_filename(request.form.get("php_content_name", "").strip()) or "pasted_input.php"
        if pasted_name and not pasted_name.lower().endswith(".php"):
            pasted_name += ".php"
        feature_mode = full_pipeline_mode
        wants_json = request.headers.get("X-Requested-With") == "XMLHttpRequest"

        uploads = [item for item in uploads if item and item.filename]

        if not uploads and not pasted_php:
            if wants_json:
                return jsonify({"error": "Please upload a PHP file or paste PHP content."}), 400
            return render_template(
                "upload.html",
                report=None,
                threshold=service.threshold,
                error="Please upload a PHP file or paste PHP content.",
            )

        invalid = [item.filename for item in uploads if not str(item.filename).lower().endswith(".php")]
        if invalid:
            if wants_json:
                return jsonify({"error": "Only .php files are accepted."}), 400
            return render_template(
                "upload.html",
                report=None,
                threshold=service.threshold,
                error="Only .php files are accepted.",
            )

        results = []
        for idx, uploaded in enumerate(uploads, start=1):
            original_name = secure_filename(uploaded.filename) or f"uploaded_{idx}.php"
            temp_name = f"{int(time.time() * 1000)}_{idx}_{original_name}"
            temp_path = ensure_dir(service.incoming_dir) / temp_name
            uploaded.save(temp_path)
            result = service.scan_file(temp_path, original_filename=original_name, input_type="file upload", feature_mode=feature_mode)
            results.append(result)

        if pasted_php:
            normalized_pasted_php = pasted_php.lstrip("\ufeff\r\n\t ")
            has_php_tag = "<?php" in normalized_pasted_php or "<?=" in normalized_pasted_php
            pasted_source = normalized_pasted_php if has_php_tag else "<?php\n" + normalized_pasted_php
            pasted_index = len(results) + 1
            temp_name = f"{int(time.time() * 1000)}_{pasted_index}_{pasted_name}"
            temp_path = ensure_dir(service.incoming_dir) / temp_name
            temp_path.write_text(pasted_source, encoding="utf-8")
            result = service.scan_file(temp_path, original_filename=pasted_name, input_type="pasted text", feature_mode=feature_mode)
            results.append(result)

        infected_count = sum(1 for item in results if item.verdict == "block")
        clean_count = sum(1 for item in results if item.verdict != "block")
        report_payload = {
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "pipeline_mode": feature_mode,
            "threshold": service.threshold,
            "files_analyzed": len(results),
            "files_infected": infected_count,
            "files_clean": clean_count,
            "results": [],
        }

        for result in results:
            payload = asdict(result)
            payload["suspicious_opcodes"] = [asdict(item) for item in result.suspicious_opcodes]
            payload["flow_steps"] = [asdict(item) for item in result.flow_steps]
            report_payload["results"].append(payload)

        if wants_json:
            return jsonify(report_payload)
        return render_template(
            "upload.html",
            report=report_payload,
            threshold=service.threshold,
            error=None,
        )

    return app


def main() -> None:
    args = parse_args()
    service = EDRNInferenceService(
        ckpt_path=args.ckpt.resolve(),
        w2v_model_path=args.w2v_model.resolve(),
        pipeline_config_path=args.config.resolve(),
        storage_root=args.storage_dir.resolve(),
        threshold=args.threshold,
        device_name=args.device,
    )
    app = create_app(service)
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()



