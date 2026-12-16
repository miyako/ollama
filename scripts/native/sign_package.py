"""Repack a native Windows archive with centrally signed PE files.

Verifies the signing evidence produced by the central signing service,
confirms every packaged PE still matches its recorded original hash,
replaces the PE set with the signed copies, records the signing provenance
in BUILD-INFO metadata and rewrites the archive plus its checksum sidecar.
"""

import hashlib
import json
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from sign_stage import WINDOWS_PE_FILES


def fail(message):
    raise SystemExit(f"sign-package: {message}")


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_entry(entry):
    relative = PurePosixPath(entry.filename)
    if (relative.is_absolute() or ".." in relative.parts
            or "\\" in entry.filename
            or stat.S_ISLNK(entry.external_attr >> 16)):
        fail(f"unsafe archive entry: {entry.filename}")


def extract(archive, root):
    with zipfile.ZipFile(archive) as package:
        infos = package.infolist()
        for entry in infos:
            check_entry(entry)
        for entry in infos:
            if entry.is_dir():
                continue
            target = root / entry.filename
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as incoming, target.open("wb") as outgoing:
                shutil.copyfileobj(incoming, outgoing)
    return infos


def rewrite(archive, infos, replacements, output):
    with zipfile.ZipFile(archive) as source, \
            zipfile.ZipFile(output, "w") as target:
        for entry in infos:
            relative = PurePosixPath(entry.filename).as_posix()
            data = replacements.get(relative)
            if data is None:
                data = source.read(entry.filename)
            info = zipfile.ZipInfo(entry.filename, entry.date_time)
            info.compress_type = entry.compress_type
            info.external_attr = entry.external_attr
            target.writestr(info, data)


def main():
    if len(sys.argv) != 5:
        fail("usage: sign_package.py <native-artifact-dir> <signed-dir> "
             "<expected-artifact-id> <output-dir>")
    native_dir = Path(sys.argv[1])
    signed_dir = Path(sys.argv[2])
    expected_artifact_id = sys.argv[3]
    output = Path(sys.argv[4])

    evidence_path = signed_dir / "evidence.json"
    if not evidence_path.is_file():
        fail("signed artifact has no evidence.json")
    evidence = json.loads(evidence_path.read_text())
    source = evidence.get("source", {})
    if source.get("repository") != "miyako/ollama":
        fail(f"unexpected signing repository: {source.get('repository')}")
    if str(source.get("artifact_id")) != expected_artifact_id:
        fail("evidence artifact id does not match the staged unsigned artifact")
    files = {item["path"]: item for item in evidence.get("files", [])}
    if set(files) != set(WINDOWS_PE_FILES):
        fail("evidence file set does not match the approved Windows PE set")

    archives = [p for p in native_dir.iterdir() if p.suffix == ".zip"]
    if len(archives) != 1:
        fail(f"expected exactly one archive in {native_dir}")
    archive = archives[0]
    checksum = archive.with_suffix(".zip.sha256")
    if not checksum.is_file() or checksum.read_text() != f"{sha256(archive)}  {archive.name}\n":
        fail(f"checksum mismatch: {archive.name}")

    with tempfile.TemporaryDirectory() as work:
        root = Path(work) / "tree"
        root.mkdir()
        infos = extract(archive, root)

        replacements = {}
        for relative in WINDOWS_PE_FILES:
            item = files[relative]
            packaged = root / relative
            if not packaged.is_file():
                fail(f"packaged file missing from archive: {relative}")
            if sha256(packaged) != item["original_sha256"]:
                fail(f"packaged file changed since staging: {relative}")
            signed = signed_dir / "signed" / Path(*PurePosixPath(relative).parts)
            if not signed.is_file():
                fail(f"signed file missing: {relative}")
            data = signed.read_bytes()
            if hashlib.sha256(data).hexdigest() == item["original_sha256"]:
                fail(f"signing did not alter {relative}")
            if item.get("signed_sha256") and \
                    hashlib.sha256(data).hexdigest() != item["signed_sha256"]:
                fail(f"signed file does not match evidence: {relative}")
            replacements[relative] = data

        provenance = {
            "service": "miyako/4d-windows-signing",
            "run_id": str(source.get("run_id")),
            "run_attempt": str(source.get("run_attempt")),
            "artifact_id": str(source.get("artifact_id")),
            "commit": source.get("commit"),
        }
        sidecar = native_dir / "windows-x86_64-BUILD-INFO.json"
        if not sidecar.is_file():
            fail("native artifact has no windows-x86_64-BUILD-INFO.json")
        info = json.loads(sidecar.read_text())
        info["authenticode"] = provenance
        encoded = (json.dumps(info, indent=2) + "\n").encode()
        replacements["Windows/BUILD-INFO.json"] = encoded

        output.mkdir(parents=True, exist_ok=True)
        repacked = output / archive.name
        rewrite(archive, infos, replacements, repacked)
        digest = sha256(repacked)
        repacked.with_suffix(".zip.sha256").write_text(f"{digest}  {repacked.name}\n")
        (output / sidecar.name).write_text(encoded.decode())
        shutil.copyfile(evidence_path, output / "evidence.json")

    print(json.dumps({"archive": repacked.name, "files": len(WINDOWS_PE_FILES)}))


if __name__ == "__main__":
    main()
