"""Windows desktop controls for the standalone patcher."""

from pathlib import Path
import queue
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


def run(api):
    manifest = api.read_manifest()
    root = tk.Tk()
    root.title(api.TITLE)
    root.minsize(630, 515)
    root.configure(bg='#f4f5f9')
    root.columnconfigure(0, weight=1)
    root.rowconfigure(1, weight=1)
    root.option_add('*Font', ('Malgun Gothic', 10))

    style = ttk.Style(root)
    style.theme_use('clam')
    style.configure('Body.TFrame', background='#f4f5f9')
    style.configure('Body.TLabel', background='#f4f5f9', foreground='#202138')
    style.configure('Caption.TLabel', background='#f4f5f9', foreground='#515771')
    style.configure('TButton', padding=(10, 6))
    style.configure('Primary.TButton', background='#49368f', foreground='#ffffff')
    style.map('Primary.TButton', background=[('disabled', '#c0b6df'), ('active', '#5d46a9')])
    style.configure('Horizontal.TProgressbar', background='#7350c3', troughcolor='#dddcea')

    banner = tk.Frame(root, bg='#231a40', padx=24, pady=16)
    banner.grid(row=0, column=0, sticky='ew')
    tk.Label(banner, text='디스가이아 3 한국어 패처', font=('Malgun Gothic', 19, 'bold'),
             bg='#231a40', fg='white').pack(anchor='w')
    tk.Label(banner, text=f"북미판 · {api.GAME_ID} 1.00   |   패치 {manifest['patch_version']}",
             bg='#231a40', fg='#d1c6ed').pack(anchor='w', pady=(4, 0))

    body = ttk.Frame(root, padding=(22, 16), style='Body.TFrame')
    body.grid(row=1, column=0, sticky='nsew')
    body.columnconfigure(0, weight=1)
    body.rowconfigure(7, weight=1)

    game = tk.StringVar()
    saves = tk.StringVar()
    status = tk.StringVar(value='Vita3K를 종료하고 게임 폴더를 선택하세요.')
    controls = []
    jobs = queue.SimpleQueue()
    busy = False

    def write(line):
        log.configure(state='normal')
        log.insert('end', line + '\n')
        log.see('end')
        log.configure(state='disabled')

    def show_game(path):
        game.set(str(path.parent))
        found = api.save_dirs(path)
        saves.set(str(found[0]) if len(found) == 1 else '')

    def select_game():
        choice = filedialog.askdirectory(parent=root, title='게임 폴더 또는 Vita3K 데이터 폴더 선택')
        if choice:
            try:
                show_game(api.resolve_start(Path(choice)))
            except (ValueError, OSError) as error:
                messagebox.showerror(api.TITLE, str(error), parent=root)

    def select_saves():
        choice = filedialog.askdirectory(parent=root, title='PCSE00022 세이브 폴더 선택')
        if choice:
            saves.set(choice)

    def row(index, title, value, browse):
        ttk.Label(body, text=title, style='Body.TLabel').grid(row=index, column=0, sticky='w', pady=(0, 5))
        edit = ttk.Entry(body, textvariable=value, width=64)
        edit.grid(row=index + 1, column=0, sticky='ew', pady=(0, 12))
        button = ttk.Button(body, text='찾아보기', command=browse)
        button.grid(row=index + 1, column=1, padx=(9, 0), pady=(0, 12))
        controls.extend((edit, button))

    row(0, 'Vita3K 게임 폴더', game, select_game)
    row(3, '세이브 폴더 · 저장된 이름을 갱신할 때 선택', saves, select_saves)

    def run_job(label, operation):
        nonlocal busy
        if busy:
            return
        if not game.get().strip():
            select_game()
        if not game.get().strip():
            return
        try:
            source = api.resolve_start(Path(game.get().strip().strip('"')))
        except (ValueError, OSError) as error:
            messagebox.showerror(api.TITLE, str(error), parent=root)
            return
        busy = True
        status.set(label + ' 중')
        write(label)
        for control in controls:
            control.state(['disabled'])
        opening_button.state(['disabled'])
        progress.start(12)

        def worker():
            try:
                result = operation(source, lambda line: jobs.put(('log', line)))
            except Exception as error:
                jobs.put(('error', str(error)))
            else:
                jobs.put(('done', result))

        threading.Thread(target=worker, daemon=True).start()

    def poll():
        nonlocal busy
        while not jobs.empty():
            kind, value = jobs.get_nowait()
            if kind == 'log':
                write(value)
                continue
            write(value)
            progress.stop()
            busy = False
            for control in controls:
                control.state(['!disabled'])
            opening_button.state(['!disabled'])
            status.set('작업 완료' if kind == 'done' else '작업 중단 · 진행 로그를 확인하세요.')
            if kind == 'error':
                messagebox.showerror(api.TITLE, value, parent=root)
        root.after(100, poll)

    def verify(source, log):
        for file, health in api.inspect(source, manifest).items():
            log(f'{file}   {health}')
        return '게임 파일 검사를 마쳤습니다.'

    def install(source, log):
        api.apply(source, manifest, progress=log)
        return '한국어 패치가 적용되어 있습니다.'

    def restore(source, log):
        api.apply(source, manifest, restore=True, progress=log)
        return '게임 데이터 3개를 원본으로 복구했습니다.'

    def migrate():
        if not saves.get().strip() and game.get().strip():
            try:
                found = api.save_dirs(api.resolve_start(Path(game.get().strip().strip('"'))))
            except (ValueError, OSError):
                found = []
            if len(found) == 1:
                saves.set(str(found[0]))
        if not saves.get().strip():
            select_saves()
        if not saves.get().strip():
            return
        directory = Path(saves.get().strip().strip('"'))

        def update(source, log):
            results = api.save_items(source, directory, manifest, update=True)
            for slot, info in results['slots'].items():
                log(f"슬롯 {slot}   이름 {len(info['entries'])}개 검사 · {info['needs_update']}개 갱신")
                if info.get('default_club_fields_updated'):
                    log(f"슬롯 {slot}   기본 귀가부 이름 갱신")
                if info.get('world_names_updated'):
                    log(f"슬롯 {slot}   위원·스테이지 이름 {info['world_names_updated']}개 갱신")
                skipped = [item for item in info['entries'] if item['status'] in ('unknown-or-custom', 'unexpected-padding')]
                if skipped:
                    log(f'슬롯 {slot}   사용자 지정 또는 확인이 필요한 이름 {len(skipped)}개 유지')
            if results['applied']:
                log(f"세이브 백업   {results['backup']}")
            return '세이브에 저장된 이름 확인을 마쳤습니다.'

        run_job('세이브 이름 갱신', update)

    def render_opening():
        ffmpeg = shutil.which('ffmpeg.exe')
        if not ffmpeg:
            ffmpeg = filedialog.askopenfilename(parent=root, title='libx264가 포함된 ffmpeg.exe 선택',
                                                 filetypes=[('FFmpeg', 'ffmpeg.exe')])
        if ffmpeg:
            run_job('오프닝 자막 적용', lambda source, log: api.opening(source, ffmpeg))

    actions = ttk.Frame(body, style='Body.TFrame')
    actions.grid(row=2, column=0, columnspan=2, sticky='ew', pady=(0, 15))
    for label, job, appearance in (('상태 검사', verify, 'TButton'),
                                   ('한국어 적용', install, 'Primary.TButton'),
                                   ('게임 데이터 복구', restore, 'TButton')):
        button = ttk.Button(actions, text=label, style=appearance,
                            command=lambda action=job, name=label: run_job(name, action))
        button.pack(side='left', padx=(0, 7))
        controls.append(button)

    extras = ttk.Frame(body, style='Body.TFrame')
    extras.grid(row=5, column=0, columnspan=2, sticky='ew', pady=(0, 14))
    save_button = ttk.Button(extras, text='세이브 이름 갱신', command=migrate)
    save_button.pack(side='left', padx=(0, 7))
    controls.append(save_button)
    opening_button = ttk.Menubutton(extras, text='오프닝 영상')
    opening_menu = tk.Menu(opening_button, tearoff=False)
    opening_menu.add_command(label='자막 적용 · FFmpeg 필요', command=render_opening)
    opening_menu.add_command(label='오프닝 원본 복구',
                             command=lambda: run_job('오프닝 복구', lambda source, log: api.opening(source, restore=True)))
    opening_button['menu'] = opening_menu
    opening_button.pack(side='left')

    ttk.Label(body, text='진행 로그', style='Body.TLabel').grid(row=6, column=0, sticky='w', pady=(0, 5))
    log = tk.Text(body, height=7, wrap='word', state='disabled', bg='#ffffff', fg='#23213a',
                  relief='solid', bd=1, padx=10, pady=8)
    log.grid(row=7, column=0, columnspan=2, sticky='nsew')
    scroll = ttk.Scrollbar(body, command=log.yview)
    scroll.grid(row=7, column=2, sticky='ns')
    log['yscrollcommand'] = scroll.set
    progress = ttk.Progressbar(body, mode='indeterminate')
    progress.grid(row=8, column=0, columnspan=3, sticky='ew', pady=(10, 3))
    ttk.Label(body, textvariable=status, style='Caption.TLabel').grid(row=9, column=0, columnspan=3, sticky='w')

    def close():
        if busy:
            status.set('진행 중인 작업이 끝나면 닫을 수 있습니다.')
        else:
            root.destroy()

    root.protocol('WM_DELETE_WINDOW', close)
    located = api.default_install()
    if located:
        show_game(located)
        write('Vita3K 설치 경로를 찾았습니다.')
    root.after(100, poll)
    root.mainloop()
