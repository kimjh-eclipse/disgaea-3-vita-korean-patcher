# 디스가이아 3 Vita 한국어 패처

《Disgaea 3: Absence of Detention》 북미판을 위한 비공식 한국어 패치입니다. Windows x64의 Vita3K에 설치된 `PCSE00022` 버전 `1.00`을 지원합니다.

[v0.1.13 패처 받기](https://github.com/kimjh-eclipse/disgaea-3-vita-korean-patcher/releases/tag/v0.1.13)

1. 게임을 저장하고 Vita3K를 종료합니다.
2. 릴리스의 `Disgaea3_Vita_KR_v0.1.13_Windows_x64.zip`을 받아 압축을 풀고 패처를 실행합니다.
3. Vita3K 데이터 폴더나 `PCSE00022/Data` 폴더를 선택한 뒤 **상태 검사**, **한국어 적용**을 누릅니다.

패처는 적용 전에 원본 파일을 백업합니다. **게임 데이터 복구**에서 원본으로 되돌릴 수 있습니다. 기존 세이브에 남은 영문 아이템·기본 동아리·학급 위원·스테이지 이름은 **세이브 이름 갱신**에서 고칠 수 있습니다. 선택 기능인 오프닝 영상 자막 적용에는 `libx264`가 포함된 FFmpeg가 필요합니다. [자세한 사용법](사용방법.txt) · [릴리스 노트](릴리스_노트.txt)

## 소스에서 실행 및 빌드

Windows x64에서 Tkinter가 포함된 Python 3.11 이상으로 `python patcher.py`를 실행할 수 있습니다. 저장소에는 패처가 사용하는 xdelta 차분 네 개와 한국어 자막 레이어가 들어 있습니다. 적용에는 지원되는 게임의 설치 파일이 필요합니다.

저장소 루트의 PowerShell에서 다음을 실행하면 단독 실행 파일이 `dist`에 생성됩니다.

```powershell
python -m pip install PyInstaller
$assets = (Get-Content release-manifest.json -Raw | ConvertFrom-Json).assets.delta_file
$assets += @('release-manifest.json', 'save-font-map.json', 'save-name-hashes.json', 'LICENSE-VCDIFF.txt', 'OFL-NotoSansKR.txt')
$dataArgs = foreach ($asset in $assets) { '--add-data'; "${asset}:." }
python -m PyInstaller --onefile --windowed --name Disgaea3-Vita-Korean-Patcher-0.1.13-Windows-x64 @dataArgs --add-data 'opening:opening' patcher.py
```

`make_release.py`는 로컬의 원본과 작업한 데이터 파일에서 차분을 다시 만들고 복원 결과를 검증하는 제작 도구입니다. `python make_release.py --help`에서 해당 입력을 확인할 수 있습니다. `build_*.py`와 번역 검수 도구는 각자 로컬 작업 파일을 입력으로 받습니다. [VCDIFF 코드 라이선스](LICENSE-VCDIFF.txt) · [Noto Sans KR 라이선스](OFL-NotoSansKR.txt)

`apply_feedback.py`는 원본 START.dat, v0.1.8의 START.dat와 ANM.dat, 해당 버전의 글꼴 매핑을 입력받아 v0.1.9의 변경분을 생성합니다. `python apply_feedback.py --help`에서 옵션을 확인할 수 있습니다.

`apply_tutorial_feedback.py`는 원본 START.dat와 v0.1.9의 START.dat 및 글꼴 매핑을 입력받아 v0.1.10의 수정 리소스를 생성합니다. v0.1.9의 글꼴 매핑은 저장소의 해당 태그에 있는 `save-font-map.json`입니다. `python apply_tutorial_feedback.py --help`에서 옵션을 확인할 수 있습니다.


v0.1.11의 제보 수정 리소스는 `apply_classroom_feedback.py`로 생성합니다. 원본 START.dat, v0.1.10의 START.dat와 글꼴 매핑 `save-font-map.json`이 필요합니다. `python apply_classroom_feedback.py --help`에서 옵션을 확인할 수 있습니다.

v0.1.12는 `apply_homeroom_feedback.py`로 생성합니다. 원본 START.dat, v0.1.11의 START.dat·ANM.dat·글꼴 매핑 `save-font-map.json`, Noto Sans KR 가변 글꼴이 필요합니다. 제보해 주신 약속한다 님께 감사드립니다.

v0.1.13은 `apply_chapter_two_feedback.py`로 생성합니다. 원본 START.dat·eboot.bin, v0.1.12의 START.dat·글꼴 매핑, Noto Sans KR 가변 글꼴이 필요합니다.
