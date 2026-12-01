#!/usr/bin/env python3
"""Prepares every artifact the CDK stacks need. Run once before the first `cdk deploy`, and again after changing code.

    python scripts/build_all.py            (from esg-reporting-poc/, works on Windows, no Docker)

Creates under build/:
    lambda-stage/<fn>/      pipeline Lambda code, with the shared modules flat next to handler.py
    docxlayer/python/       python-docx, python-pptx, matplotlib for Lambda (Linux x86_64, Python 3.12)
    layer/python/           recent boto3 (the platform Lambda needs the bedrock-agentcore client)
    pglayer/python/         pg8000 for the Lambdas inside the VPC
    agent.zip               AgentCore Runtime code package (Linux arm64)
    gluelib/                esg_contracts.py for the Glue extract job (CDK zips this folder, so the module keeps its name)
"""
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
PIPELINE = ["validate_input", "athena_query", "section_gen", "validation", "filter_sections", "assembly_doc"]


def _force_remove(func, path, _exc) -> None:
    """rmtree error handler: clear the read-only flag (Windows / OneDrive) and try once more."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def reset_dir(d: Path) -> None:
    """Empty a build folder. OneDrive and antivirus may hold files for a moment, so retry; if the folder still cannot be
    removed, clear what is inside and reuse it. Fails loudly instead of leaving a half-deleted folder for CDK to zip."""
    for attempt in range(5):
        if not d.exists():
            break
        shutil.rmtree(d, onerror=_force_remove)
        if not d.exists():
            break
        time.sleep(1 + attempt)
    if d.exists():
        for child in d.iterdir():
            if child.is_dir():
                shutil.rmtree(child, onerror=_force_remove)
            else:
                _force_remove(os.unlink, str(child), None)
        left = list(d.iterdir())
        if left:
            raise SystemExit(f"Cannot clean {d}: {left[0]} is locked. Pause OneDrive sync or close programs using it, then run again.")
    d.mkdir(parents=True, exist_ok=True)


def pip(target: Path, *args: str) -> None:
    reset_dir(target)
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "--target", str(target), *args], check=True)


def prune_layer(root: Path) -> None:
    """Drop bundled test suites and bytecode caches so the docx layer stays well under the 250 MB Lambda limit."""
    for d in sorted(root.rglob("*"), reverse=True):
        if not d.is_dir():
            continue
        top = d.relative_to(root).parts[0]
        if d.name == "__pycache__" or (d.name == "tests" and top in ("numpy", "matplotlib", "fontTools")):
            shutil.rmtree(d, ignore_errors=True)


def stage_lambdas() -> None:
    stage = BUILD / "lambda-stage"
    reset_dir(stage)
    for fn in PIPELINE:
        d = stage / fn
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "lambda" / fn / "handler.py", d / "handler.py")
        for f in (ROOT / "lambda" / "_shared").glob("*.py"):  # handlers import the shared modules as top-level modules
            shutil.copy2(f, d / f.name)
    print(f"staged {len(PIPELINE)} Lambda packages")


def stage_gluelib() -> None:
    d = BUILD / "gluelib"
    reset_dir(d)
    shutil.copy2(ROOT / "glue_jobs" / "esg_contracts.py", d / "esg_contracts.py")
    print("staged Glue library")


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    stage_lambdas()
    stage_gluelib()
    pip(BUILD / "docxlayer" / "python", "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
        "--only-binary=:all:", "python-docx>=1.1.0", "python-pptx>=1.0", "matplotlib>=3.8", "python-dateutil<3")
    prune_layer(BUILD / "docxlayer" / "python")
    print("docx layer ready (python-docx, python-pptx, matplotlib)")
    pip(BUILD / "layer" / "python", "boto3>=1.40")
    print("boto3 layer ready")
    pip(BUILD / "pglayer" / "python", "pg8000>=1.31", "python-dateutil<3")
    print("pg layer ready")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_agent_zip.py")], check=True)
    verify()
    print("all artifacts ready")


def verify() -> None:
    """Never hand CDK an empty package: Lambda rejects it ("Uploaded file must be a non-empty zip")."""
    problems = [f"lambda-stage/{fn}/handler.py" for fn in PIPELINE if not (BUILD / "lambda-stage" / fn / "handler.py").is_file()]
    for d in ("docxlayer/python", "layer/python", "pglayer/python", "gluelib"):
        if not any((BUILD / d).glob("*")):
            problems.append(f"{d}/ (empty)")
    if not (BUILD / "agent.zip").is_file():
        problems.append("agent.zip")
    if problems:
        raise SystemExit("Build incomplete, do not deploy: " + ", ".join(problems))


if __name__ == "__main__":
    main()
