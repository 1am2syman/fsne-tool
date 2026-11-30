# /// script
# requires-python = ">=3.11"
# dependencies = ["lief==0.17.6"]
# ///
"""Build the FSNE-branded interpreter; see runtime/README.md for the pinned tool.

Only resources and the PE checksum/signature metadata change. The original
PSF-signed python.exe stays intact; the derived fsne.exe is unsigned.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import tempfile
from pathlib import Path

# Build-only dependency resolved by uv from the inline script metadata.
import lief  # pyright: ignore[reportMissingImports]

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime/windows-x64"
MANIFEST = ROOT / "runtime/windows-x64.manifest.json"
ICON = ROOT / "desktop/assets/fsne.ico"
BRANDING = {
    "FileDescription": "FSNE Server",
    "InternalName": "fsne",
    "OriginalFilename": "fsne.exe",
    "ProductName": "FSNE",
}


def _brand_version(raw: bytes, offset: int = 0) -> bytes:
    """Rebuild aligned VERSIONINFO blocks, retaining CPython versions/notices."""
    length, value_length, kind = struct.unpack_from("<HHH", raw, offset)
    key_end = offset + 6
    while raw[key_end:key_end + 2] != b"\0\0":
        key_end += 2
    key = raw[offset + 6:key_end].decode("utf-16-le")
    value_start = (key_end + 5) & ~3
    value_end = value_start + value_length * (2 if kind else 1)
    value = raw[value_start:value_end]
    children = []
    child = (value_end + 3) & ~3
    while child < offset + length:
        children.append(_brand_version(raw, child))
        child = (child + struct.unpack_from("<H", raw, child)[0] + 3) & ~3
    if key in BRANDING:
        value = (BRANDING[key] + "\0").encode("utf-16-le")
        value_length = len(value) // 2
    block = bytearray(struct.pack("<HHH", 0, value_length, kind))
    block.extend((key + "\0").encode("utf-16-le"))
    block.extend(b"\0" * (-len(block) % 4))
    block.extend(value)
    for content in children:
        block.extend(b"\0" * (-len(block) % 4))
        block.extend(content)
    struct.pack_into("<H", block, 0, len(block))
    return bytes(block)


def _directory(identifier: int):
    node = lief.PE.ResourceDirectory()
    node.id = identifier
    return node


def _resource(identifier: int, content: bytes):
    node = _directory(identifier)
    data = lief.PE.ResourceData(list(content), 0)
    data.id = 1033  # English (US), matching the upstream resources.
    node.add_child(data)
    return node


def build(output: Path) -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    source = RUNTIME / "python.exe"
    if hashlib.sha256(source.read_bytes()).hexdigest() != manifest["files"][source.name]:
        raise ValueError("Bundled python.exe does not match its manifest")
    binary = lief.PE.parse(source)
    if binary is None or not binary.has_resources:
        raise ValueError("Bundled python.exe has no PE resources")
    resources = binary.resources
    version = next(node for node in resources.childs if node.id == 16)
    for name in version.childs:
        for language in name.childs:
            language.content = _brand_version(bytes(language.content))

    # Replace the entire icon group so every size comes from the FSNE icon.
    resources.delete_child(3)
    resources.delete_child(14)
    icons = _directory(3)
    icon = ICON.read_bytes()
    reserved, kind, count = struct.unpack_from("<HHH", icon)
    if (reserved, kind) != (0, 1):
        raise ValueError("FSNE asset is not an ICO file")
    group = bytearray(struct.pack("<HHH", 0, 1, count))
    for index in range(count):
        entry = 6 + index * 16
        size, offset = struct.unpack_from("<II", icon, entry + 8)
        group.extend(icon[entry:entry + 12])
        group.extend(struct.pack("<H", index + 1))
        icons.add_child(_resource(index + 1, icon[offset:offset + size]))
    resources.add_child(icons)
    groups = _directory(14)
    groups.add_child(_resource(1, bytes(group)))
    resources.add_child(groups)

    # A changed resource invalidates Authenticode; never present PSF's old
    # signature as if it signed this FSNE derivative.
    certificate = binary.data_directory(lief.PE.DataDirectory.TYPES.CERTIFICATE_TABLE)
    certificate.rva = 0
    certificate.size = 0
    config = lief.PE.Builder.config_t()
    config.overlay = False
    config.debug = False
    config.load_configuration = False
    config.tls = False
    config.relocations = False
    binary.optional_header.checksum = 0
    binary.write(output, config)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify without changing the shipped executable")
    args = parser.parse_args()
    destination = RUNTIME / "fsne.exe"
    with tempfile.TemporaryDirectory(prefix="fsne-brand-", dir=ROOT / "runtime") as directory:
        output = Path(directory) / "fsne.exe"
        build(output)
        digest = hashlib.sha256(output.read_bytes()).hexdigest()
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if args.check:
            if (output.read_bytes() != destination.read_bytes()
                    or manifest["files"].get("fsne.exe") != digest):
                raise ValueError("Rebuild fsne.exe and its manifest with runtime/brand_server.py")
            print("FSNE executable is reproducible")
        else:
            destination.write_bytes(output.read_bytes())
            manifest["files"]["fsne.exe"] = digest
            manifest["files"] = dict(sorted(manifest["files"].items()))
            MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            print(f"Built fsne.exe: {digest}")


if __name__ == "__main__":
    main()
