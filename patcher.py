"""Apply the embedded PCSE00022 Korean VCDIFF patch."""

import argparse
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime
import shutil
import subprocess
import sys
import tempfile

from vcdiff import apply_delta
import migrate_item_names
import opening_runtime

ROOT = Path(__file__).resolve().parent
TITLE = "디스가이아 3 북미판 한국어 패처"
GAME_ID = "PCSE00022"
ORIGINAL_SHA256 = "f1c474abc8a3a75ae992e5dcfd652282973a0626768ebd8cd898dad8c66f4627"
START_PREVIEW_SHA256 = {
    "9b13f93b41ef799fe8a5f8f288945ba8711bd69e67b73d36db11439b47d772bd",
    "dae842f936b08a86f23cc72cb5fe8a266ed86a82e96006f4da35294be2123fa4",
    "42013d60cd1c0d75d44e76881d16eb56bbf82d61ec482598bbc376e88bc4202e",
    "6b2fa4ae34dbe9bf0620fc8affe1dc60087a3d7faf6f54641cabdab04481384e",
    "c0a7dad1452e3b49b0e4c2381e1bf0de7be4e359758c9cd8cfdd9ef6cc4dcff4",
    "558caee3d578f6eb288c83a31cdbc4c2729612931fe69a76855699ac36509991",
    "a20537722b53d9375937e43793cc03b070868a2465139ee1c20451a43f3cc4ff",
    "36cd9f3c04202e26a042346bac2a516ee39a3a6fe12ec7a02f6f774e80d898a8",
    "3e64efc27a22d577c48dbf2ef4a21bf8e6324c758c685927c94835c38c18b69a",
    "871847ec7dc07ea6cc0448b07ee947c6a9aa546ba850bbd0fb4c0bbe1375882b",
    "462c364300ca2e0d4823aeb6644a02b245d01c14127852c0826576c12c85016d",
    "fde85f4d765b14ffcc7a0bfd68dc7dacedfde5aa48cb26eb27d24a54542ead50",
    "53b1d48fa24f396baff40ef7781d6d6315a5a44bc0899f68fe7f9f48fb36a489",
    "29f6acd69481047d9e8c248f03f4d8fdb88f36ed636ca0062f2a885d86e47220",
    "ecf3cc8276d0c19f1444f25f1b5c0ae749b23cb62f022161c41a74619f8d2af8",
    "4359f9a7e056da7bd1885091c0814e5125d87f6b90dcc1b4f816a3347df1c133",
}
PREVIEW_SHA256 = {
    "start.dat": START_PREVIEW_SHA256,
    "anm.dat": {
        "0c55fb28fe0a81b59375213b6190d4dd3bb172df8271ebddedfdc8dca4613b76",
        "b2a57405f5d8e7a4f213f912ad8605afc8ba0bf45f659b50fdc4529e1e014d69",
        "c5dcfd130593b02391dc86540a9a8b36babf52fc9dd9ca264e7cc6deaf379a42",
        "b049dca96720a2280ef1b2aefc9cacdc29f7dc09571b505e6057d83a6a643a54",
    },
}


def sha256(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_manifest():
    return json.loads((ROOT / "release-manifest.json").read_text(encoding="utf-8"))


def resolve_start(path):
    path = path.expanduser().resolve(strict=True)
    if path.is_file() and path.name.casefold() == 'start.dat':
        return path
    for candidate in (path / 'START.dat', path / 'Data' / 'START.dat',
                      path / 'app' / GAME_ID / 'Data' / 'START.dat',
                      path / 'ux0' / 'app' / GAME_ID / 'Data' / 'START.dat',
                      path / 'fs' / 'ux0' / 'app' / GAME_ID / 'Data' / 'START.dat',
                      path / 'portable' / 'fs' / 'ux0' / 'app' / GAME_ID / 'Data' / 'START.dat'):
        if candidate.is_file():
            return candidate
    raise ValueError('선택한 위치에서 PCSE00022의 Data/START.dat를 찾지 못했습니다.')


def default_install():
    for variable in ('APPDATA', 'LOCALAPPDATA'):
        if os.environ.get(variable):
            try:
                return resolve_start(Path(os.environ[variable]) / 'Vita3K')
            except (OSError, ValueError):
                continue
    return None


def save_dirs(start):
    if start.parent.parent.name.casefold() != GAME_ID.casefold() or start.parents[2].name.casefold() != 'app':
        return []
    return sorted(path for path in (start.parents[3] / 'user').glob(f'*/savedata/{GAME_ID}') if path.is_dir())


def asset_path(start, asset):
    folder = start.parent
    if asset['file'] == 'eboot.bin' and folder.name.casefold() == 'data':
        folder = folder.parent
    return folder / asset['file']


def inspect(start, manifest):
    states = {}
    for asset in manifest['assets']:
        path = asset_path(start, asset)
        if not path.is_file():
            states[path.name] = '파일 없음'
            continue
        observed = sha256(path)
        if observed == asset['target_sha256']:
            states[path.name] = '한국어 적용됨'
        elif observed == asset['source_sha256']:
            states[path.name] = '지원 원본'
        elif observed in PREVIEW_SHA256.get(path.name.casefold(), ()):
            states[path.name] = '이전 한국어 패치'
        else:
            states[path.name] = '지원하지 않는 파일'
        backup = path.with_name(path.name + '.pre-korean')
        if backup.is_file():
            verified = sha256(backup) == asset['source_sha256']
            states[path.name] += ' · 원본 백업 확인' if verified else ' · 원본 백업 해시 불일치'
        elif observed != asset['source_sha256'] and states[path.name] != '지원하지 않는 파일':
            states[path.name] += ' · 원본 백업 없음'
    return states


def save_items(start, directory, manifest, update=False, backup=None):
    expected = next(asset['target_sha256'] for asset in manifest['assets'] if asset['file'] == 'START.dat')
    if sha256(start) != expected:
        raise ValueError('한국어 패치를 먼저 적용한 뒤 세이브 이름을 갱신하세요.')
    directory = directory.expanduser().resolve(strict=True)
    if not directory.is_dir():
        raise ValueError('PCSE00022 세이브 폴더를 선택하세요.')
    alias_index = json.loads((ROOT / 'save-name-hashes.json').read_text(encoding='utf-8'))
    font_map = json.loads((ROOT / 'save-font-map.json').read_text(encoding='utf-8'))
    if update and backup is None:
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        base = directory.parent.parent if directory.parent.name.casefold() == 'savedata' else directory.parent
        backup = base / 'Disgaea3-Korean-Backups' / f'{GAME_ID}-{stamp}'
    return migrate_item_names.reconcile(directory, start, alias_index, font_map, backup if update else None)


def opening(start, ffmpeg=None, restore=False):
    if not restore and (not ffmpeg or not Path(ffmpeg).is_file()):
        raise ValueError('오프닝 자막을 생성하려면 libx264가 포함된 ffmpeg.exe를 선택하세요.')
    return opening_runtime.apply(start.with_name('dis3.mp4'), ROOT / 'opening', ffmpeg, vita3k_running, restore)


def render(source, output, asset):
    if sha256(source) != asset["source_sha256"]:
        raise ValueError(f"북미판 PCSE00022 1.00의 원본 {asset['file']}이 필요합니다.")
    delta = (ROOT / asset["delta_file"]).read_bytes()
    if hashlib.sha256(delta).hexdigest() != asset["delta_sha256"]:
        raise ValueError("패치 파일이 손상되었습니다.")
    apply_delta(source, delta, output)
    if sha256(output) != asset["target_sha256"]:
        raise ValueError("적용 결과의 SHA-256이 일치하지 않습니다.")


def vita3k_running():
    if sys.platform != "win32":
        return False
    tasklist = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tasklist.exe"
    result = subprocess.run(
        [str(tasklist), "/FI", "IMAGENAME eq Vita3K.exe", "/FO", "CSV", "/NH"],
        check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return b'"vita3k.exe"' in result.stdout.lower()


def plan_asset(resource, asset, restore):
    backup = resource.with_name(resource.name + ".pre-korean")
    current = sha256(resource)
    original, target = asset["source_sha256"], asset["target_sha256"]
    previews = PREVIEW_SHA256.get(resource.name.casefold(), ())
    if current not in {original, target, *previews}:
        raise ValueError(f"{resource.name}의 지원 원본은 북미판 PCSE00022 1.00입니다.")
    expected = original if restore else target
    if current == expected:
        return None
    if backup.exists() and sha256(backup) != original:
        raise ValueError(f"{backup.name}의 SHA-256이 일치하지 않습니다.")
    if current != original and not backup.is_file():
        raise ValueError(f"{backup.name}을 찾을 수 없습니다.")
    return resource, asset, backup, current, expected


def apply(resource, manifest, restore=False, progress=lambda _: None):
    resource = resolve_start(resource)
    eligible = []
    for asset in manifest["assets"]:
        path = asset_path(resource, asset)
        if asset.get('optional') and (not path.is_file() or sha256(path) not in
                                      (asset["source_sha256"], asset["target_sha256"])):
            progress(f'{path.name} · 지원 원본이 없어 이 파일의 번역을 건너뜁니다.')
            continue
        eligible.append((path, asset))
    paths = [plan_asset(path, asset, restore) for path, asset in eligible]
    changes = [change for change in paths if change is not None]
    result = {asset["file"]: asset["source_sha256" if restore else "target_sha256"]
              for _, asset in eligible}
    if not changes:
        return result
    if vita3k_running():
        raise ValueError("Vita3K를 종료한 뒤 다시 실행하세요.")

    with tempfile.TemporaryDirectory(dir=resource.parent, prefix=".disgaea3-ko-") as folder:
        temp = Path(folder)
        ready = []
        for live, asset, backup, current, expected in changes:
            progress(f'{live.name} 준비 및 검증 중')
            staged = temp / live.name
            if restore:
                shutil.copyfile(backup, staged)
            else:
                render(backup if backup.is_file() else live, staged, asset)
            prior = temp / (live.name + ".prior")
            shutil.copyfile(live, prior)
            if sha256(staged) != expected or sha256(prior) != current:
                raise ValueError(f"{live.name}의 적용 파일을 검증할 수 없습니다.")
            if not backup.exists():
                try:
                    with backup.open("xb") as handle, prior.open("rb") as original:
                        shutil.copyfileobj(original, handle)
                except FileExistsError:
                    pass
                except OSError:
                    backup.unlink(missing_ok=True)
                    raise
                if sha256(backup) != asset["source_sha256"]:
                    raise ValueError(f"{backup.name}의 SHA-256이 일치하지 않습니다.")
            ready.append((live, staged, prior, current))
        if vita3k_running() or any(sha256(live) != current for live, _, _, current in ready):
            raise ValueError("적용 중 파일 상태가 변경되었습니다. Vita3K를 닫고 다시 실행하세요.")
        installed = []
        try:
            for live, staged, prior, _ in ready:
                os.replace(staged, live)
                installed.append((live, prior))
                progress(f'{live.name} 완료')
        except OSError:
            for live, prior in reversed(installed):
                os.replace(prior, live)
            raise
    return result


def cli(argv):
    parser = argparse.ArgumentParser(description=TITLE)
    parser.add_argument("--resource", type=Path, required=True)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument('--restore', action='store_true')
    actions.add_argument('--inspect', action='store_true')
    actions.add_argument('--build-to', type=Path, metavar='OUTPUT_DIRECTORY')
    actions.add_argument('--check-saves', type=Path, metavar='SAVE_DIRECTORY')
    actions.add_argument('--update-saves', type=Path, metavar='SAVE_DIRECTORY')
    actions.add_argument('--opening-ffmpeg', type=Path, metavar='FFMPEG_EXE')
    actions.add_argument('--restore-opening', action='store_true')
    parser.add_argument('--backup-dir', type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args(argv)
    try:
        manifest = read_manifest()
        resource = resolve_start(args.resource)
        result = {'ok': True}
        if args.build_to:
            if args.build_to.exists():
                raise FileExistsError(args.build_to)
            with tempfile.TemporaryDirectory(dir=args.build_to.resolve().parent) as folder:
                output = Path(folder) / "Data"
                output.mkdir()
                for asset in manifest["assets"]:
                    name = asset["file"]
                    render(asset_path(resource, asset), output / name, asset)
                output.rename(args.build_to)
            result['sha256'] = {asset['file']: asset['target_sha256'] for asset in manifest['assets']}
        elif args.inspect:
            result['status'] = inspect(resource, manifest)
        elif args.check_saves or args.update_saves:
            result['saves'] = save_items(resource, args.update_saves or args.check_saves, manifest,
                                         bool(args.update_saves), args.backup_dir)
        elif args.opening_ffmpeg or args.restore_opening:
            result['opening'] = opening(resource, args.opening_ffmpeg, args.restore_opening)
        else:
            result['sha256'] = apply(resource, manifest, args.restore)
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        result = {"ok": False, "error": str(error)}
    message = json.dumps(result, ensure_ascii=False)
    if args.report:
        args.report.write_text(message + "\n", encoding="utf-8")
    if sys.stdout:
        print(message)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(cli(sys.argv[1:]))
    import patcher_ui

    patcher_ui.run(sys.modules[__name__])
