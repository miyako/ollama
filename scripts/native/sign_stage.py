"""Stage the Windows PE payload of a native archive for central signing.

Reads the ``native-windows-x86_64`` build artifact (archive, checksum sidecar
and BUILD-INFO metadata), verifies the archive contract, extracts every PE
file under ``Windows/`` and writes them to the output directory preserving
their archive-relative paths. The staged set must match WINDOWS_PE_FILES
exactly so the central signing policy stays authoritative.
"""

import hashlib
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

WINDOWS_PE_FILES = [
    "Windows/lib/ollama/ggml-base.dll",
    "Windows/lib/ollama/ggml-cpu-alderlake.dll",
    "Windows/lib/ollama/ggml-cpu-cannonlake.dll",
    "Windows/lib/ollama/ggml-cpu-cascadelake.dll",
    "Windows/lib/ollama/ggml-cpu-cooperlake.dll",
    "Windows/lib/ollama/ggml-cpu-haswell.dll",
    "Windows/lib/ollama/ggml-cpu-icelake.dll",
    "Windows/lib/ollama/ggml-cpu-ivybridge.dll",
    "Windows/lib/ollama/ggml-cpu-piledriver.dll",
    "Windows/lib/ollama/ggml-cpu-sandybridge.dll",
    "Windows/lib/ollama/ggml-cpu-sapphirerapids.dll",
    "Windows/lib/ollama/ggml-cpu-skylakex.dll",
    "Windows/lib/ollama/ggml-cpu-sse42.dll",
    "Windows/lib/ollama/ggml-cpu-x64.dll",
    "Windows/lib/ollama/ggml-cpu-zen4.dll",
    "Windows/lib/ollama/ggml.dll",
    "Windows/lib/ollama/libgcc_s_seh-1.dll",
    "Windows/lib/ollama/libllama-common.dll",
    "Windows/lib/ollama/libllama-quantize-impl.dll",
    "Windows/lib/ollama/libllama-server-impl.dll",
    "Windows/lib/ollama/libllama.dll",
    "Windows/lib/ollama/libmtmd.dll",
    "Windows/lib/ollama/libstdc++-6.dll",
    "Windows/lib/ollama/libwinpthread-1.dll",
    "Windows/lib/ollama/llama-quantize.exe",
    "Windows/lib/ollama/llama-server.exe",
    "Windows/ollama.exe",
]

PE_SUFFIXES = {".exe", ".dll"}


def fail(message):
    raise SystemExit(f"sign-stage: {message}")


def main():
    if len(sys.argv) != 3:
        fail("usage: sign_stage.py <native-artifact-dir> <output-dir>")
    downloads = Path(sys.argv[1])
    output = Path(sys.argv[2])

    archives = [p for p in downloads.iterdir() if p.suffix == ".zip"]
    if len(archives) != 1:
        fail(f"expected exactly one archive in {downloads}, found {len(archives)}")
    archive = archives[0]
    checksum = archive.with_suffix(".zip.sha256")
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if not checksum.is_file() or checksum.read_text() != f"{digest}  {archive.name}\n":
        fail(f"checksum mismatch: {archive.name}")

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        with zipfile.ZipFile(archive) as package:
            for entry in package.infolist():
                relative = PurePosixPath(entry.filename)
                if (relative.is_absolute() or ".." in relative.parts
                        or "\\" in entry.filename or entry.is_dir()):
                    fail(f"unsafe archive entry: {entry.filename}")
                target = root / entry.filename
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(entry) as incoming, target.open("wb") as outgoing:
                    shutil.copyfileobj(incoming, outgoing)

        payload = root / "Windows"
        if not payload.is_dir():
            fail("archive has no Windows/ payload directory")
        found = sorted(
            p.relative_to(root).as_posix()
            for p in payload.rglob("*")
            if p.is_file() and p.suffix.lower() in PE_SUFFIXES
        )
        expected = sorted(WINDOWS_PE_FILES)
        if found != expected:
            missing = sorted(set(expected) - set(found))
            extra = sorted(set(found) - set(expected))
            fail(f"PE set mismatch; missing={missing} extra={extra}")

        for relative in WINDOWS_PE_FILES:
            source = root / relative
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)

    print(json.dumps({"archive": archive.name, "files": len(WINDOWS_PE_FILES)}))


if __name__ == "__main__":
    main()
