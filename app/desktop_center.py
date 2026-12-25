"""Small native launcher window; the main Vacuum UI remains a local web app."""
import subprocess
import sys
import webbrowser
import threading
import queue
import tkinter as tk
from vacuum import __version__
from tkinter import ttk, filedialog, messagebox, simpledialog

def show(root_path,read_url,load_config,save_config,lock,runtime):
    root=tk.Tk()
    root.title("Vacuum — Центр запуска")
    root.minsize(510,650)
    frame=ttk.Frame(root,padding=24);frame.pack(fill="both",expand=True)
    ttk.Label(frame,text="Vacuum",font=("TkDefaultFont",24,"bold")).pack(anchor="w")
    ttk.Label(frame,text="Запуск · подключение · восстановление",wraplength=460).pack(anchor="w",pady=(3,20))
    status=tk.StringVar(value="Проверка локального сервера…")
    ttk.Label(frame,textvariable=status,wraplength=460).pack(anchor="w",pady=8)
    child=None
    background_active=False
    probe={"url":None,"running":False}
    def probe_server():
        # read_url() performs an HTTP request with a timeout; never block the Tk event loop with it.
        if probe["running"]:return
        probe["running"]=True
        def work():
            try:probe["url"]=read_url()
            finally:probe["running"]=False
        threading.Thread(target=work,daemon=True).start()
    def pulse():
        probe_server()
        url=probe["url"]
        if background_active:
            status.set("Выполняется операция. Не закрывайте центр до завершения.")
            root.after(1500,pulse);return
        status.set("Приложение запущено: "+url if url else "Подготовка приложения…" if child and child.poll() is None else "Сервер не запущен. Откройте приложение для начала работы.")
        root.after(1500,pulse)
    def start():
        nonlocal child
        url=read_url()
        if url: webbrowser.open(url);return
        if child and child.poll() is None:return
        child=subprocess.Popen([sys.executable,str(root_path/"launch.py"),"--background"],cwd=root_path)
        status.set("Подготовка приложения…")
    def config():
        subprocess.Popen([sys.executable,str(root_path/"launch.py"),"--configure"],cwd=root_path)
    def recover():
        if read_url():
            messagebox.showwarning("Vacuum","Сначала остановите сервер штатно в окне запуска.");return
        path=filedialog.askopenfilename(title="Выберите резервную копию",filetypes=[("SQLite","*.sqlite3 *.db"),("Все файлы","*")])
        if not path:return
        if not messagebox.askyesno("Восстановление","Создать отдельную копию, отключить восстановленные автоматизации и выбрать её при следующем запуске? Текущая база останется без изменений."):return
        def task():
            from recovery import restore_copy
            with lock(runtime/"setup.lock"),lock(runtime/"server.lock"):
                config={};load_config(root_path/".env",config)
                provider=config.get("VACUUM_PROVIDER","simulator")
                new=restore_copy(path,root_path/"recovered",provider)
                config["VACUUM_DB"]=str(new)
                save_config(root_path/".env",config)
        # Integrity checks and copying can take a while; keep the window responsive.
        background(task,lambda _:messagebox.showinfo("Vacuum","Копия готова. Запустите Vacuum. Прежняя база не изменена.",parent=root))
    def update():
        if read_url():
            messagebox.showwarning("Vacuum","Остановите сервер перед обновлением.");return
        archive=filedialog.askopenfilename(title="Выберите доверенный архив Vacuum",filetypes=[("ZIP","*.zip")])
        if not archive:return
        digest=simpledialog.askstring("Проверка обновления","Введите SHA-256 из доверенного источника (не из самого архива):",parent=root)
        if not digest:return
        if not messagebox.askyesno("Обновление","Создать новую папку с приложением, конфигурацией и копией текущей базы? Старый Vacuum останется без изменений. Автоматизации в новой копии будут выключены."):return
        def task():
            from update_manager import prepare_update
            return prepare_update(root_path,archive,digest.strip(),copy_data=True)
        background(task,lambda target:messagebox.showinfo("Обновление готово",f"Новая версия распакована в:\n{target}\nОткройте её двойным щелчком «Запустить Vacuum». Для отката используйте старую папку.",parent=root))
    def background(task,done):
        nonlocal background_active
        if background_active:
            messagebox.showinfo("Vacuum","Другая операция уже выполняется.",parent=root);return
        background_active=True
        # Tk stays on the main thread; worker sends only data via queue.
        results=queue.Queue(maxsize=1)
        def work():
            try:results.put((True,task()))
            except Exception as exc:results.put((False,type(exc).__name__+": "+str(exc)[:200]))
        threading.Thread(target=work,daemon=True).start()
        def poll():
            nonlocal background_active
            try:ok,result=results.get_nowait()
            except queue.Empty:root.after(150,poll);return
            background_active=False
            if ok:done(result)
            else:messagebox.showerror("Vacuum",result,parent=root)
        root.after(150,poll)
    def online_update():
        if read_url():
            messagebox.showwarning("Vacuum","Остановите сервер перед обновлением.");return
        from release_fetch import latest,version_tuple,download_and_prepare
        if not messagebox.askyesno("GitHub","Проверить публичный репозиторий literarum/vacuum-ci на наличие релиза?",parent=root):return
        def found(release):
            if version_tuple(release["tag"])<=version_tuple("v"+__version__):
                messagebox.showinfo("Обновление","Более новой стабильной версии нет.",parent=root);return
            digest=simpledialog.askstring("Обновление "+release["tag"],"Введите независимую доверенную SHA-256. Без неё установка невозможна.",parent=root)
            if not digest:return
            if not messagebox.askyesno("Обновление","Скачать архив и подготовить отдельную версию без запуска? Старая версия сохранится.",parent=root):return
            def ready(target):
                messagebox.showinfo("Обновление готово",f"Новая папка: {target}\nОткройте её двойным щелчком «Запустить Vacuum». Автоматизации отключены.",parent=root)
            background(lambda:download_and_prepare(root_path,release,digest),ready)
        background(latest,found)
    def optional(feature,module,script):
        from launch import venv_python
        py=venv_python()
        if not py.exists():
            messagebox.showinfo("Vacuum","Сначала запустите Vacuum для подготовки окружения.");return
        probe=subprocess.run([str(py),"-c",f"import importlib.util; raise SystemExit(0 if importlib.util.find_spec('{module}') else 1)"],cwd=root_path,capture_output=True)
        if probe.returncode!=0:
            if read_url():
                messagebox.showwarning("Vacuum","Остановите сервер перед установкой дополнительного компонента.");return
            if not messagebox.askyesno("Vacuum","Установить дополнительный компонент из PyPI? Требуется интернет.",parent=root):return
            def install():
                subprocess.check_call([str(py),str(root_path/"install_optional.py"),feature],cwd=root_path)
            background(install,lambda _:subprocess.Popen([str(py),str(root_path/script)],cwd=root_path))
            return
        subprocess.Popen([str(py),str(root_path/script)],cwd=root_path)
    def native():
        optional("window","webview","native_window.py")
    def lan():
        optional("discovery","zeroconf","lan_discovery.py")
    def startup_toggle():
        try:
            from startup import startup_entry,set_startup
            target,_=startup_entry(root_path)
            enabled=not target.exists()
            if not messagebox.askyesno("Вход в систему",("Открывать центр запуска Vacuum при входе в систему? Сервер и робот автоматически не стартуют." if enabled else "Отключить запуск центра Vacuum при входе?")):return
            set_startup(root_path,enabled)
            messagebox.showinfo("Vacuum","Автозапуск центра "+("включён." if enabled else "выключен."))
        except Exception as exc: messagebox.showerror("Автозапуск",str(exc)[:300])
    def tray_open():
        from launch import venv_python
        py=venv_python()
        if not py.exists():
            messagebox.showinfo("Vacuum","Сначала запустите Vacuum для подготовки окружения.");return
        probe=subprocess.run([str(py),"-c","import importlib.util; raise SystemExit(0 if importlib.util.find_spec('pystray') else 1)"],cwd=root_path,capture_output=True)
        if probe.returncode==0:
            subprocess.Popen([str(py),str(root_path/"launch.py"),"--tray"],cwd=root_path);return
        if read_url():
            messagebox.showinfo("Vacuum","Для первой установки трея остановите сервер.");return
        if not messagebox.askyesno("Системный трей","Установить дополнительный модуль системного трея из PyPI и открыть значок? Требуется интернет."):return
        # Keep installation off the Tk thread. The helper holds the same locks as the launcher.
        subprocess.Popen([sys.executable,str(root_path/"install_tray.py")],cwd=root_path)
    def close_center():
        if background_active and not messagebox.askyesno("Vacuum","Операция ещё выполняется. Закрыть центр?",parent=root):return
        root.destroy()
    root.protocol("WM_DELETE_WINDOW",close_center)
    for title,fn in [("Открыть Vacuum",start),("Настроить подключение",config),("Восстановить из резервной копии",recover),("Подготовить обновление",update),("Проверить обновления GitHub",online_update),("Открыть отдельное окно (WebView)",native),("Найти Home Assistant в сети",lan),("Автозапуск при входе",startup_toggle),("Системный трей (дополнительно)",tray_open),("Закрыть центр запуска",close_center)]:
        ttk.Button(frame,text=title,command=fn).pack(fill="x",pady=5)
    ttk.Label(frame,text="Закрытие центра не останавливает сервер или физический робот.",wraplength=460).pack(anchor="w",pady=(16,0))
    pulse();root.mainloop()
    return 0
