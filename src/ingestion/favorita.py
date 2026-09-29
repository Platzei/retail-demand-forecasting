from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from . import journal


SOURCE = "favorita"
DEFAULT_COMPETITION = "favorita-grocery-sales-forecasting"


def load_favorita_file(
    file_name: str,
    output_dir: Path,
    journal_path: Path,
    competition: str = DEFAULT_COMPETITION,
    kaggle_executable: str | None = None,
    runner: Callable = subprocess.run,
) -> dict:
    if Path(file_name).name != file_name:
        raise ValueError("file_name must not contain a path")

    batch_id = f"{competition}:{file_name}"
    output_path = output_dir / file_name
    if output_path.exists() and journal.was_successful(journal_path, SOURCE, batch_id):
        attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id)
        journal.finish_attempt(journal_path, attempt_id, "SKIPPED", file_count=1)
        return {"status": "SKIPPED", "path": output_path, "batch_id": batch_id}

    attempt_id = journal.start_attempt(journal_path, SOURCE, batch_id)
    try:
        executable = kaggle_executable or shutil.which("kaggle")
        if not executable:
            raise RuntimeError(
                "Kaggle CLI is not installed. Install requirements and configure Kaggle credentials."
            )

        output_dir.mkdir(parents=True, exist_ok=True)
        environment = os.environ.copy()
        credential_file = Path.home() / ".kaggle" / "kaggle.json"
        if "KAGGLE_API_TOKEN" not in environment and credential_file.exists():
            credentials = json.loads(credential_file.read_text(encoding="utf-8"))
            key = credentials.get("key", "")
            if key.startswith("KGAT_"):
                environment["KAGGLE_API_TOKEN"] = key
        with tempfile.TemporaryDirectory(prefix=".download-", dir=output_dir) as temporary_dir:
            command = [
                executable,
                "competitions",
                "download",
                "-c",
                competition,
                "-f",
                file_name,
                "-p",
                temporary_dir,
                "--force",
                "--quiet",
            ]
            result = runner(
                command, capture_output=True, text=True, timeout=300, check=False, env=environment
            )
            if result.returncode != 0:
                message = (result.stderr or result.stdout or "Kaggle CLI failed").strip()
                raise RuntimeError(message)

            downloaded_path = Path(temporary_dir) / file_name
            if not downloaded_path.exists():
                raise RuntimeError(f"Kaggle CLI did not create expected file: {file_name}")
            os.replace(downloaded_path, output_path)

        journal.finish_attempt(journal_path, attempt_id, "SUCCESS", file_count=1)
        return {"status": "SUCCESS", "path": output_path, "batch_id": batch_id}
    except Exception as error:
        journal.finish_attempt(journal_path, attempt_id, "FAILED", file_count=0, error_text=str(error))
        raise
