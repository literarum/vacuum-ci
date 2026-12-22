"""Optional native connection wizard for a person's own Home Assistant; never contacts or
commands a robot. The usual way is the browser wizard («Аккаунт ECOVACS»). The demo mode and
the ECOVACS Open API key were removed in v0.27."""
import re
import json

PROVIDERS = {"home_assistant": "Мой Home Assistant"}
FIELDS = {
    "VACUUM_TOKEN": ("Локальный пароль Vacuum (от 16 символов)", True),
    "HA_URL": ("Адрес Home Assistant", False),
    "HA_TOKEN": ("Долгоживущий токен Home Assistant", True),
    "HA_ENTITY": ("Идентификатор робота (vacuum.…)", False),
}
REQUIRED = {"home_assistant": ("VACUUM_TOKEN", "HA_URL", "HA_TOKEN", "HA_ENTITY")}
STATION_FIELDS = {
    "empty":("Опустошение","button"),"wash":("Промывка мопов","button"),"dry":("Сушка","button"),
    "clean_base":("Самоочистка станции","button"),"wash_interval":("Интервал промывки","number"),
    "empty_frequency":("Частота опустошения","select"),"auto_empty":("Автоопустошение","switch"),
    "continuous":("Продолжение после зарядки","switch")
}
STATION_SENSOR_FIELDS={"clean_water":"Чистая вода","dirty_water":"Грязная вода","dust_bag":"Мешок","tray":"Поддон","detergent":"Моющее средство","charging":"Зарядка","temperature":"Температура","mop_life":"Ресурс мопов","bag_life":"Ресурс мешка"}

def station_config(old,station,controls,sensors):
    """Optional manual entity bindings; no network or changes to unrelated controls."""
    station=station.strip()
    if station and not re.fullmatch(r"sensor\.[a-z0-9_]+",station): raise ValueError("Состояние станции: нужен sensor.…")
    out=dict(old)
    for field,values,domains in (
        ("HA_CONTROLS",controls,{k:v[1] for k,v in STATION_FIELDS.items()}),
        ("HA_STATION_SENSORS",sensors,{k:"sensor|binary_sensor" for k in STATION_SENSOR_FIELDS})):
        try: mapping=json.loads(old.get(field,"{}"))
        except ValueError: raise ValueError("Некорректная существующая настройка "+field) from None
        if not isinstance(mapping,dict):raise ValueError("Некорректная существующая настройка "+field)
        for k,v in values.items():
            v=v.strip()
            if k not in domains or (v and not re.fullmatch(r"(?:"+domains[k]+r")\.[a-z0-9_]+",v)):
                raise ValueError("Проверьте идентификатор сущности: "+k)
            if v:mapping[k]=v
            else:mapping.pop(k,None)
        if any(not isinstance(v,str) for v in mapping.values()) or len(set(mapping.values()))!=len(mapping):raise ValueError("Повторяющиеся или неверные сущности")
        out[field]=json.dumps(mapping,separators=(",",":"))
    out["HA_STATION_ENTITY"]=station
    return out

DEFAULTS = {"HA_URL": "http://homeassistant.local:8123", "HA_ENTITY": "vacuum.deebot"}


def build_config(old, provider, values, validate_url):
    if provider not in PROVIDERS:
        raise ValueError("Выберите способ подключения.")
    config = dict(old)
    for key in REQUIRED[provider]:
        raw = values.get(key, "")
        value = raw if FIELDS[key][1] else raw.strip()
        if FIELDS[key][1] and not value:
            value = old.get(key, "")
        if not value or any(c in value for c in "\r\n"):
            raise ValueError("Заполните поле: " + FIELDS[key][0])
        config[key] = value
    if not 16 <= len(config["VACUUM_TOKEN"]) <= 512:
        raise ValueError("Локальный пароль должен содержать от 16 до 512 символов.")
    if provider == "home_assistant":
        try:
            config["HA_URL"] = validate_url(config["HA_URL"])
        except ValueError:
            raise ValueError("Укажите корректный HTTP(S)-адрес Home Assistant без пароля в URL.") from None
        if not re.fullmatch(r"vacuum\.[a-z0-9_]+", config["HA_ENTITY"]):
            raise ValueError("Идентификатор должен иметь вид vacuum.deebot.")
        if old.get("HA_ENTITY") and (old.get("HA_ENTITY")!=config["HA_ENTITY"] or old.get("HA_URL")!=config["HA_URL"]):
            # A changed robot/origin invalidates previous explicit bindings.
            for key in ("HA_CONTROLS","HA_STATION_ENTITY","HA_STATION_SENSORS","HA_BATTERY_ENTITY","HA_MAP_ENTITY","HA_GEOMETRY_ENTITY","HA_ROOM_AREAS","HA_ROOM_FRAME","HA_ROOM_REVISION"):
                config.pop(key,None)
            config.pop("VACUUM_DB",None)
    if provider != old.get("VACUUM_PROVIDER", "none"):
        config.pop("VACUUM_DB", None)
    for key in ("ECOVACS_AK", "ECOVACS_NICK", "ECOVACS_REGION"):   # retired Open API settings
        config.pop(key, None)
    config["VACUUM_PROVIDER"] = provider
    return config


def show(path, load, save, validate_url, active):
    """Return None if no desktop GUI is available (CLI fallback)."""
    try:
        import tkinter as tk
        from tkinter import ttk, messagebox
        root = tk.Tk()
    except Exception as exc:
        # TclError may not exist if tkinter import itself failed.
        if isinstance(exc, (ImportError, RuntimeError)) or type(exc).__name__ == "TclError":
            return None
        raise
    root.title("Vacuum · Подключение робота")
    root.option_add("*Font", ("TkDefaultFont", 11))
    root.minsize(600, 510)
    old = {}
    try:
        load(path, old)
    except Exception:
        messagebox.showerror("Vacuum", "Не удалось прочитать конфигурацию. Файл не изменён.", parent=root)
        root.destroy()
        return 1
    current = old.get("VACUUM_PROVIDER", "")
    if current not in PROVIDERS:
        current = "home_assistant"
    body = ttk.Frame(root, padding=22)
    body.pack(fill="both", expand=True)
    body.columnconfigure(0, weight=1)
    ttk.Label(body, text="Подключение робота", font=("TkDefaultFont", 17, "bold")).grid(sticky="w")
    ttk.Label(body, text="Настройки сохраняются только на этом компьютере. Команды роботу не отправляются.",
              wraplength=545).grid(sticky="w", pady=(8, 14))
    selected = tk.StringVar(value=PROVIDERS[current])
    choice = ttk.Combobox(body, textvariable=selected, values=list(PROVIDERS.values()), state="readonly")
    choice.grid(sticky="ew")
    form = ttk.Frame(body)
    form.grid(sticky="nsew", pady=12)
    form.columnconfigure(0, weight=1)
    values = {}
    station_draft = dict(old)
    def station_dialog():
        win=tk.Toplevel(root);win.title("Vacuum · Станция");win.transient(root);win.minsize(560,480)
        frame=ttk.Frame(win,padding=16);frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="Сущности именно вашего DEEBOT из Home Assistant. Все поля необязательны. При смене робота или адреса прежние привязки сбрасываются.",wraplength=530).pack(anchor="w",pady=4)
        ttk.Label(frame,text="Состояние станции (sensor.…)",wraplength=530).pack(anchor="w")
        st=tk.StringVar(value=station_draft.get("HA_STATION_ENTITY",""));ttk.Entry(frame,textvariable=st).pack(fill="x",pady=(0,8))
        tabs=ttk.Notebook(frame);tabs.pack(fill="both",expand=True)
        groups=[]
        for field,labels,title in (("HA_CONTROLS",{k:v[0] for k,v in STATION_FIELDS.items()},"Команды и настройки"),("HA_STATION_SENSORS",STATION_SENSOR_FIELDS,"Датчики")):
            panel=ttk.Frame(tabs,padding=6);tabs.add(panel,text=title);panel.columnconfigure(1,weight=1)
            try: previous=json.loads(station_draft.get(field,"{}"))
            except ValueError:previous={}
            if not isinstance(previous,dict):previous={}
            vv={}
            for i,(key,label) in enumerate(labels.items()):
                ttk.Label(panel,text=label,wraplength=220).grid(row=i,column=0,sticky="w",padx=3,pady=3)
                var=tk.StringVar(value=previous.get(key,""));vv[key]=var
                ttk.Entry(panel,textvariable=var).grid(row=i,column=1,sticky="ew",padx=3,pady=3)
            groups.append(vv)
        def apply():
            try: result=station_config(station_draft,st.get(),{k:v.get() for k,v in groups[0].items()},{k:v.get() for k,v in groups[1].items()})
            except ValueError as exc:messagebox.showerror("Проверьте поля",str(exc),parent=win);return
            station_draft.update(result);win.destroy()
        ttk.Button(frame,text="Применить к настройкам подключения",command=apply).pack(anchor="e",pady=8)
        win.grab_set()
    def provider():
        return next(k for k, v in PROVIDERS.items() if selected.get() == v)
    def render(_=None):
        for w in form.winfo_children():
            w.destroy()
        values.clear()
        for key in REQUIRED[provider()]:
            title, secret = FIELDS[key]
            ttk.Label(form, text=title + (" · пустое поле сохранит прежнее значение" if secret and old.get(key) else ""),
                      wraplength=545).grid(sticky="w", pady=(5, 2))
            var = tk.StringVar(value="" if secret else old.get(key, DEFAULTS.get(key, "")))
            values[key] = var
            ttk.Entry(form, textvariable=var, show="*" if secret else "").grid(sticky="ew")
        ttk.Button(form,text="Дополнительно: станция и датчики…",command=station_dialog).grid(sticky="ew",pady=8)
    choice.bind("<<ComboboxSelected>>", render)
    render()
    ttk.Label(body, text="После изменения подключения перезапустите Vacuum. Старые базы данных сохраняются.",
              wraplength=545).grid(sticky="w", pady=8)
    buttons = ttk.Frame(body)
    buttons.grid(sticky="e", pady=(8, 0))
    outcome = 0
    def commit(start=False):
        nonlocal outcome
        try:
            config = build_config(station_draft if provider()=="home_assistant" else old, provider(), {k: v.get() for k,v in values.items()}, validate_url)
            save(path, config)
        except ValueError as exc:
            messagebox.showerror("Проверьте настройки", str(exc), parent=root)
            return
        except OSError:
            messagebox.showerror("Vacuum", "Не удалось сохранить настройки. Проверьте права на папку.", parent=root)
            return
        running = active()
        outcome = 2 if start and not running else 0
        if not outcome:
            messagebox.showinfo("Настройки сохранены", ("Выключите Vacuum (кнопка «Завершить работу и выйти» внизу боковой панели) и снова дважды щёлкните «Запустить Vacuum»." if running else "Теперь дважды щёлкните «Запустить Vacuum»."), parent=root)
        root.destroy()
    ttk.Button(buttons, text="Отмена", command=root.destroy).pack(side="left", padx=5)
    ttk.Button(buttons, text="Сохранить", command=commit).pack(side="left", padx=5)
    ttk.Button(buttons, text="Сохранить и запустить", command=lambda:commit(True)).pack(side="left")
    root.mainloop()
    return outcome
