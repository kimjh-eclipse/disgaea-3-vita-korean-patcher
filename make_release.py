"""Build and verify the standalone Windows patcher and its raw xdelta."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from build_opening_video import bake_layers
from migrate_item_names import build_alias_index
from patcher import ORIGINAL_SHA256, ROOT, asset_path, sha256
from vcdiff import apply_delta

SOURCES = {
    "START.dat": ORIGINAL_SHA256,
    "ANM.dat": "5bb3460fa4a21a0da5b50bf8aa8fcb5059d33091b7ef7aff0f1816e16257ac80",
    "BG.dat": "e994976a40e244c7c7a4dd35ce75e4364a8057b6efe6e62ad3dc814c707e81a2",
    "eboot.bin": "3a3dba639c8c77e42c9877a51f5c6e2fca05499e60259376d17899b3a9ca6b93",
}


def package(original, localized, xdelta, version, font_map, legacy, release_zip=False):
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    name = f"Disgaea3-Vita-Korean-Patcher-{version}-Windows-x64"
    with tempfile.TemporaryDirectory(prefix="disgaea3-ko-build-") as directory:
        stage = Path(directory)
        deltas = []
        assets = []
        for filename, source_hash in SOURCES.items():
            if filename not in localized:
                continue
            old = asset_path(original / "START.dat", {"file": filename})
            new = localized[filename]
            if sha256(old) != source_hash:
                raise ValueError(f"Unsupported USA 1.00 origin: {filename}")
            target_hash = sha256(new)
            if target_hash == source_hash:
                raise ValueError(f"The localized file matches the original: {filename}")
            delta = stage / f"PCSE00022-1.00-ko-{Path(filename).stem}.xdelta"
            subprocess.run(
                [str(xdelta), "-e", "-A", "-S", "none", "-B", "33554432", "-W", "8388608",
                 "-s", str(old), str(new), str(delta)],
                check=True,
            )
            patch = delta.read_bytes()
            checked = stage / filename
            apply_delta(old, patch, checked)
            if sha256(checked) != target_hash:
                raise ValueError(f"Delta round trip failed: {filename}")
            checked.unlink()
            deltas.append(delta)
            assets.append({
                "file": filename,
                "delta_file": delta.name,
                "source_sha256": source_hash,
                "target_sha256": target_hash,
                "delta_sha256": hashlib.sha256(patch).hexdigest(),
            })
            if filename == "eboot.bin":
                assets[-1]["optional"] = True
        manifest = {
            "title_id": "PCSE00022",
            "game_version": "1.00",
            "patch_version": version,
            "path": "Data",
            "assets": assets,
        }
        manifest_file = stage / "release-manifest.json"
        manifest_file.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        licenses = (ROOT / "LICENSE-VCDIFF.txt", ROOT / "OFL-NotoSansKR.txt")
        index = stage / 'save-name-hashes.json'
        index.write_text(json.dumps(build_alias_index(original / 'START.dat', [localized['START.dat'], *legacy]),
                                    separators=(',', ':')) + '\n', encoding='utf-8')
        save_font = stage / 'save-font-map.json'
        shutil.copyfile(font_map, save_font)
        opening = stage / 'opening'
        bake_layers(opening, Path('C:/Windows/Fonts/NotoSansKR-VF.ttf'))
        bundles = [part for path in (*deltas, manifest_file, *licenses, index, save_font)
                   for part in ("--add-data", f"{path}{os.pathsep}.")]
        bundles.extend(['--add-data', f'{opening}{os.pathsep}opening'])
        subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--onefile", "--windowed", "--noconfirm",
             "--name", name, "--distpath", str(stage / "dist"), "--workpath", str(stage / "build"),
             "--specpath", str(stage), "--paths", str(ROOT), *bundles, str(ROOT / "patcher.py")],
            check=True,
        )
        exe = stage / "dist" / f"{name}.exe"
        report_file = stage / "verification.json"
        verified = stage / "verified"
        subprocess.run(
            [str(exe), "--resource", str(original / "START.dat"), "--build-to", str(verified),
             "--report", str(report_file)],
            check=True,
        )
        result = json.loads(report_file.read_text(encoding="utf-8"))
        if not result.get("ok") or any(
            sha256(verified / asset["file"]) != asset["target_sha256"] for asset in assets
        ):
            raise ValueError("The standalone executable failed its round trip")
        for path in (exe, *deltas, manifest_file, *licenses):
            shutil.copy2(path, out / path.name)
        if release_zip:
            docs = (ROOT / '사용방법.txt', ROOT / '릴리스_노트.txt')
            contents = [exe, *docs, manifest_file, *licenses]
            listing = stage / 'SHA256SUMS.txt'
            listing.write_text(''.join(f'{sha256(path)}  {path.name}\n' for path in contents), encoding='utf-8')
            contents.append(listing)
            release = out / f'Disgaea3_Vita_KR_v{version}_Windows_x64.zip'
            with ZipFile(release, 'w', compression=ZIP_DEFLATED) as package_file:
                for path in contents:
                    package_file.write(path, path.name)
            with ZipFile(release) as package_file:
                if package_file.testzip() is not None or any(
                    hashlib.sha256(package_file.read(path.name)).hexdigest() != sha256(path) for path in contents
                ):
                    raise ValueError('ZIP round trip failed')
            print(f'{release.name}: {sha256(release)}')
    print(f"Standalone patcher and xdelta verified. Destination: {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--original", type=Path, metavar="ORIGINAL_DATA_DIRECTORY", required=True)
    parser.add_argument("--start", type=Path, required=True)
    parser.add_argument("--animation", type=Path, required=True)
    parser.add_argument("--background", type=Path)
    parser.add_argument("--eboot", type=Path)
    parser.add_argument("--xdelta", type=Path, default=ROOT.parent / "xdelta.exe")
    parser.add_argument("--version", default="0.1.0-preview")
    parser.add_argument('--save-font-map', type=Path, default=ROOT / 'font-map.0.1.8.local.json')
    parser.add_argument('--legacy', type=Path, action='append', default=[])
    parser.add_argument('--release-zip', action='store_true')
    args = parser.parse_args()
    translated = {"START.dat": args.start.resolve(strict=True), "ANM.dat": args.animation.resolve(strict=True)}
    if args.background:
        translated["BG.dat"] = args.background.resolve(strict=True)
    if args.eboot:
        translated["eboot.bin"] = args.eboot.resolve(strict=True)
    package(args.original.resolve(strict=True), translated,
            args.xdelta.resolve(strict=True), args.version, args.save_font_map, args.legacy, args.release_zip)


if __name__ == "__main__":
    main()
