"""Typed extended controls. Entity routing is server configuration, never client input."""
import asyncio
import json
import math
import re
from .providers import ProviderError

# label, allowed HA domains, simulator descriptor, dock-only
CATALOG = {
    "empty": ("Опустошить контейнер", ("button",), {}, True),
    "wash": ("Промыть мопы", ("button",), {}, True),
    "dry": ("Сушка мопов", ("button",), {}, True),
    "clean_base": ("Самоочистка станции", ("button",), {}, True),
    "relocate": ("Уточнить положение", ("button",), {}, False),
    "volume": ("Громкость", ("number",), {"min":0,"max":100,"step":1,"value":50}, False),
    "clean_count": ("Количество проходов", ("number",), {"min":1,"max":4,"step":1,"value":1}, False),     # as HA's ecovacs entity: 1–4
    "wash_interval": ("Интервал промывки, мин", ("number",), {"min":1,"max":60,"step":1,"value":15}, False),     # v0.47: 1–60 min
    "scrub_mode": ("Интенсивность мытья пола", ("select","number"), {"options":["standard","deep"],"value":"standard"}, False),
    "mop_wash_mode": ("Интенсивность промывки мопов", ("select","number"), {"options":["standard","intensive","deep"],"value":"standard"}, False),
    "hot_water_wash": ("Промывка мопов горячей водой", ("switch",), {"value":False}, False),
    "water_flow": ("Подача воды", ("select","number"), {"options":["low","medium","high","ultra"],"value":"medium"}, False),
    "work_mode": ("Режим работы", ("select",), {"options":["vacuum","mop","both","vacuum_then_mop"],"value":"vacuum"}, False),
    "efficiency": ("Эффективность", ("select",), {"options":["standard","energy_efficient"],"value":"standard"}, False),
    "empty_frequency": ("Частота автоочистки", ("select",), {"options":["standard","smart"],"value":"standard"}, False),
    "auto_empty": ("Автоочистка", ("switch",), {"value":True}, False),
    "carpet_boost": ("Усиление на коврах", ("switch",), {"value":True}, False),
    "child_lock": ("Детский замок", ("switch",), {"value":False}, False),
    "continuous": ("Продолжение после зарядки", ("switch",), {"value":True}, False),
    "advanced": ("Расширенный режим", ("switch",), {"value":False}, False),
    "border_spin": ("Обработка краёв", ("switch",), {"value":False}, False),
    "border_switch": ("Обработка границ", ("switch",), {"value":True}, False),
    "clean_preference": ("Настройки комнат", ("switch",), {"value":False}, False),
    # v0.40: the remaining switches of Home Assistant's ECOVACS integration (switch.py keys
    # true_detect, move_up_warning, cross_map_border_warning, safe_protect).
    "true_detect": ("Распознавание препятствий (TrueDetect)", ("switch",), {"value":True}, False),
    "move_up_warning": ("Предупреждение, когда робота поднимают", ("switch",), {"value":True}, False),
    "cross_map_border_warning": ("Предупреждение о выезде за границу карты", ("switch",), {"value":True}, False),
    "safe_protect": ("Защитный режим (Safe protect в Home Assistant)", ("switch",), {"value":False}, False),
    "active_map": ("Активная карта", ("select",), {"options":["demo-1"],"value":"demo-1"}, False),
    "reset_filter": ("Сброс ресурса фильтра после замены", ("button",), {}, False),
    "reset_brush": ("Сброс ресурса основной щётки после замены", ("button",), {}, False),
    "reset_side_brush": ("Сброс ресурса боковой щётки после замены", ("button",), {}, False),
    "reset_mop": ("Сброс ресурса мопов после замены", ("button",), {}, False),
}
class ControlRejected(ProviderError):
    """Validation failed before a service call."""

IDLE_ONLY = {"relocate","active_map","child_lock","advanced","reset_filter","reset_brush","reset_side_brush","reset_mop"}
def parse_mapping(raw):
    try: data=json.loads(raw)
    except (TypeError,ValueError): raise RuntimeError("HA_CONTROLS must be a JSON object") from None
    if not isinstance(data,dict): raise RuntimeError("HA_CONTROLS must be a JSON object")
    for key,entity in data.items():
        if key not in CATALOG or not isinstance(entity,str) or not re.fullmatch(r"(button|number|select|switch)\.[a-z0-9_]+",entity) or entity.split(".")[0] not in CATALOG[key][1]:
            raise RuntimeError("Invalid HA_CONTROLS mapping")
    if len(set(data.values())) != len(data): raise RuntimeError("Duplicate HA control entity")
    return data

def number(x):
    return type(x) in (int,float) and abs(x)<=1e12 and math.isfinite(x)

def validate_value(d,value):
    kind=d["kind"]
    if kind=="button": ok=value is None
    elif kind=="switch": ok=type(value) is bool
    elif kind=="select": ok=isinstance(value,str) and value in d["options"]
    else:
        ok=number(value) and d["min"]<=value<=d["max"]
        if ok:
            steps=(value-d["min"])/d["step"]
            ok=math.isclose(steps,round(steps),rel_tol=0,abs_tol=1e-7)
    if not ok: raise ProviderError("Invalid control value")

def descriptor(key,entity,raw):
    if not isinstance(raw,dict) or raw.get("entity_id")!=entity or raw.get("state") in (None,"unavailable"): raise ProviderError("Control unavailable")
    kind=entity.split(".")[0]; a=raw.get("attributes",{}); state=raw["state"]
    if state=="unknown" and kind!="button": raise ProviderError("Control unavailable")
    if not isinstance(a,dict): raise ProviderError("Invalid control metadata")
    d={"key":key,"label":CATALOG[key][0],"kind":kind,"dock_only":CATALOG[key][3],"idle_only":key in IDLE_ONLY,"status":"declared"}
    if kind=="switch":
        if state not in ("on","off"): raise ProviderError("Invalid switch state")
        d["value"]=state=="on"
    elif kind=="select":
        opts=a.get("options")
        if not isinstance(opts,list) or not 1<=len(opts)<=100 or any(not isinstance(x,str) or len(x)>120 for x in opts) or state not in opts: raise ProviderError("Invalid options")
        d.update(options=opts,value=state)
    elif kind=="number":
        lo,hi,step=(a.get(k) for k in ("min","max","step"))
        if not all(number(x) for x in (lo,hi,step)) or not lo<=hi or step<=0 or max(abs(lo),abs(hi))>1e6 or (hi-lo)/step>1e7: raise ProviderError("Invalid numeric bounds")
        try: val=float(state)
        except (ValueError,TypeError): raise ProviderError("Invalid number state") from None
        if not number(val) or not lo<=val<=hi: raise ProviderError("Invalid number state")
        d.update(min=lo,max=hi,step=step,value=val)
    return d

# v0.37 — settings the ECOVACS app has but Home Assistant has no entity for. Sent as ECOVACS JSON
# commands through vacuum.send_command (deebot-client CustomCommand). Names and values are those
# read from and confirmed on a DEEBOT T30C (firmware 1.41) by the ha-ecovacs integration
# (github.com/anilkusaksiz/ha-ecovacs, patches/app_settings.py and patches/r0321c.py, merged
# 09.10.2026); the scrubbing type is deebot-client's SetWaterInfo(sweep_type) (SweepType 1/2).
# The robot sends no answer through Home Assistant, so the page shows «отправлено», not a
# reading; a rejection ("rcp not support") is read from Home Assistant's log afterwards.
# v0.47: any whole number of minutes from 1 to 60 (the ECOVACS app offers a few of them; whether
# the T30C firmware keeps every value is unverified — the setting is read back from getWashInfo).
WASH_MINUTES = [str(m) for m in range(1, 61)]
DIRECT_FIRST = {"wash_interval"}
DIRECT = {
    # v0.48: deebot-client SetWorkMode {"mode": WorkMode} (events/work_mode.py: 0 vacuum+mop, 1 vacuum,
    # 2 mop, 3 mop after vacuum) — used when Home Assistant's work_mode entity is missing or disabled.
    "work_mode": ("Режим работы", "select", {"options":["vacuum","mop","both","vacuum_then_mop"],"value":None,"hint":"Пылесос, мытьё, оба или сначала пылесос"},
                  lambda v: ("setWorkMode", {"mode": {"both":0,"vacuum":1,"mop":2,"vacuum_then_mop":3}[v]})),
    "water_flow": ("Подача воды", "number", {"min":0,"max":50,"step":1,"value":None,"hint":"0 — сухо, 50 — максимум (шкала ECOVACS T30)"},
                   lambda v: ("setWaterInfo", {"customAmount": int(v)})),
    "scrub_mode": ("Интенсивность мытья пола", "select", {"options":["standard","deep"],"value":None,"hint":"Глубокое — сильнее прижим и медленнее проход"},
                   lambda v: ("setWaterInfo", {"sweepType": {"standard":1,"deep":2}[v]})),
    "mop_wash_mode": ("Промывка мопов на станции", "select", {"options":["eco","standard","deep","max"],"value":None,"hint":"Глубокая — дольше и больше воды. Четвёртый уровень есть не у всех станций"},
                      lambda v: ("setWashInfo", {"mode": {"eco":0,"standard":1,"deep":2,"max":3}[v]})),
    # v0.54: names and values seen in captures of the ECOVACS app (client.py#2027); not confirmed on a T30C.
    # The robot's answer decides: a refused setting is marked «не поддерживается» and not sent again.
    "area_speed": ("Темп мытья", "select", {"options":["quick","standard","deep"],"value":None,"hint":"Быстрый — для лёгкой уборки, глубокий — медленнее и тщательнее"},
                   lambda v: ("setCustomAreaMode", {"sweepMode": {"standard":0,"deep":1,"quick":2}[v]})),
    "wash_interval": ("Дополнительная промывка во время уборки", "select", {"options":["by_room",*WASH_MINUTES],"value":None,"hint":"Как часто робот возвращается промыть мопы: после каждой комнаты или каждые 1–60 минут"},
                      lambda v: ("setWashInfo", {"wiseMode":1} if v=="by_room" else {"wiseMode":0,"interval":int(v)})),
    # v0.47: passes per cleaning — deebot-client's SetCleanCount (in the T30 profiles ulzked/qdajz8).
    # Home Assistant's own number.<robot>_clean_count is created disabled, so without it the
    # setting could not be changed at all. Range 1–4 as Home Assistant's entity allows.
    "clean_count": ("Количество проходов", "number", {"min":1,"max":4,"step":1,"value":None,"hint":"Сколько раз робот проходит каждое место за уборку"},
                    lambda v: ("setCleanCount", {"count": int(v)})),
    "dry_mop": ("Работа без воды", "switch", {"value":None,"hint":"Робот моет без подачи воды (если бак пуст)"},
                lambda v: ("setWashInfo", {"dryMop": int(bool(v))})),
    "drying_duration": ("Сушка мопов", "select", {"options":["120","180","240"],"value":None,"hint":"Длительность сушки горячим воздухом, минут"},
                        lambda v: ("setDryingDuration", {"duration": int(v)})),
    "dust_power": ("Сила автоочистки", "select", {"options":["quiet","standard"],"value":None,"hint":"Тихая — меньше шума станции"},
                   lambda v: ("setAutoEmpty", {"intensity": {"quiet":0,"standard":1}[v], "enable": 1})),
    "mop_expand": ("Выдвижной моп у краёв (TruEdge)", "switch", {"value":None,"hint":"Моп выдвигается к плинтусам"},
                   lambda v: ("setMopExpandState", {"enable": int(bool(v))})),
    "carpet_first": ("Сначала ковры", "switch", {"value":None,"hint":"Пылесосит ковры до влажной уборки"},
                     lambda v: ("setSwitchState", {"carpetCleaningFirst": int(bool(v))})),
    "floor_direction": ("Мыть вдоль досок пола", "switch", {"value":None,"hint":"Проходы по направлению паркета"},
                        lambda v: ("setSwitchState", {"floorDirectionClean": int(bool(v))})),
    # v0.43: the rest of the T30C app settings the same source confirmed (ha-ecovacs app_settings.py).
    "carpet_fine": ("Тщательная уборка ковров", "switch", {"value":None,"hint":"Робот медленнее и плотнее проходит ковры"},
                    lambda v: ("setSwitchState", {"carpetCleaningFine": int(bool(v))})),
    "carpet_detect": ("Распознавание ковров", "select", {"options":["standard","sensitive"],"value":None,"hint":"Чувствительное — замечает и тонкие коврики (мопы поднимаются над ними)"},
                      lambda v: ("setSwitchState", {"ultrasonicRecognizeLevel": {"standard":0,"sensitive":1}[v]})),
    "cleaning_solution": ("Моющее средство автоматически", "switch", {"value":None,"hint":"Станция сама добавляет средство в воду (если в станции есть отсек)"},
                          lambda v: ("setCfState", {"enable": int(bool(v))})),
}
OPTION_LABELS = {"quick":"Быстрый","max":"Максимальная","standard":"Стандартная","deep":"Глубокая","eco":"Экономная","by_room":"После каждой комнаты",
                 "120":"2 часа","180":"3 часа","240":"4 часа","quiet":"Тихая","sensitive":"Чувствительное",
                 **{m:"Каждые "+m+" мин" for m in WASH_MINUTES}}

def command_id(command,params):
    """One firmware setting: setSwitchState carries several, told apart by its key."""
    return command+(":"+next(iter(params)) if command=="setSwitchState" and params else "")

async def send_direct(owner,key,value):
    """Validate one DIRECT setting and send it. With «Скрытые возможности прошивки» (firmware.py)
    the robot's own answer is read: a setting the firmware refused once (20003) is not sent again,
    and a refusal now is a rejection, not a silent «sent»."""
    d=direct_descriptor(key); d.pop("value",None)
    if d["kind"]=="switch": ok=type(value) is bool
    elif d["kind"]=="select": ok=value in d["options"]
    else: ok=type(value) in (int,float) and d["min"]<=value<=d["max"] and float(value).is_integer()
    if not ok: raise ControlRejected("Invalid control value")
    command,params=DIRECT[key][3](value)
    fw=getattr(owner,"firmware",None)
    cid=command_id(command,params)
    if fw and fw.refused(cid): raise ControlRejected("Прошивка робота не поддерживает эту настройку (ECOVACS 20003)")
    if fw and fw.can_read():
        answer=await fw.ask(command,params)
        fw.record(cid,answer,DIRECT[key][0])
        if answer and answer.get("code") not in (0,None):
            raise ControlRejected("Робот отклонил настройку (код ECOVACS "+str(answer.get("code"))+")")
    else:
        await owner.provider.raw(command,params)
    owner.sent[key]=value

def direct_descriptor(key,last=None):
    label,kind,meta,_=DIRECT[key]
    d={"key":key,"label":label,"kind":kind,"dock_only":False,"idle_only":False,"status":"command",**meta}
    if last is not None: d["value"]=last
    return d

class HAControls:
    def __init__(self, provider, mapping):
        self.provider=provider; self.mapping=mapping; self.sent={}; self._ecovacs=None; self._asked=0.; self.firmware=None
    async def get(self,key):
        if key not in self.mapping: raise ProviderError("Control not configured")
        ent=self.mapping[key]
        return descriptor(key,ent,await self.provider._call("GET","/api/states/"+ent))
    async def list(self):
        # bounded concurrency, no full HA state dump
        sem=asyncio.Semaphore(4)
        async def one(k):
            async with sem:
                try: return await self.get(k)
                except ProviderError: return {"key":k,"label":CATALOG[k][0],"status":"unavailable"}
        rows=await asyncio.gather(*(one(k) for k in self.mapping))
        if await self.ecovacs():
            # v0.47: wash_interval goes straight to the robot (1–60 min); the ECOVACS entity is 10–25.
            rows=[r for r in rows if r["key"] not in DIRECT_FIRST]
            have={r["key"] for r in rows if r.get("status")=="declared"}
            rows=[r for r in rows if r.get("status")=="declared" or r["key"] not in DIRECT]
            rows+= [direct_descriptor(k,self.sent.get(k)) for k in DIRECT if k not in have]
        return rows
    async def ecovacs(self):
        """Direct ECOVACS settings only for a robot of the ECOVACS integration."""
        import time
        if self._ecovacs is None or (self._ecovacs is False and time.monotonic()-self._asked>60):
            self._asked=time.monotonic()
            try: cfg=await self.provider._call("GET","/api/config")
            except Exception: cfg=None          # no answer: ask again in a minute
            self._ecovacs="ecovacs" in (cfg.get("components") or []) if isinstance(cfg,dict) else False
        return self._ecovacs
    async def execute(self,key,value):
        if key in DIRECT and (key not in self.mapping or key in DIRECT_FIRST):
            if not await self.ecovacs(): raise ControlRejected("Control not configured")
            return await send_direct(self,key,value)
        try:
            d=await self.get(key); validate_value(d,value)
        except ProviderError as exc:
            # the bound entity is gone or disabled: the robot's own command, when there is one
            if key in DIRECT and await self.ecovacs(): return await send_direct(self,key,value)
            raise ControlRejected(str(exc)) from None
        kind=d["kind"]; payload={"entity_id":self.mapping[key]}
        if kind=="button": action="press"
        elif kind=="switch": action="turn_on" if value else "turn_off"
        elif kind=="select": action="select_option"; payload["option"]=value
        else: action="set_value"; payload["value"]=value
        await self.provider._call("POST",f"/api/services/{kind}/{action}",json=payload)
        if key=="clean_count": self.sent[key]=value

SIM_DIRECT=tuple(k for k in DIRECT if k not in CATALOG)

class SimControls:
    def __init__(self,provider):
        self.provider=provider; self.firmware=None; self.sent={}
        self.values={k:v[2].get("value") for k,v in CATALOG.items()}
    async def list(self):
        return [self.get(k) for k in CATALOG]+[direct_descriptor(k,self.sent.get(k)) for k in SIM_DIRECT]
    def get(self,k):
        if k in SIM_DIRECT: return direct_descriptor(k,self.sent.get(k))
        if k not in CATALOG: raise ProviderError("Unknown control")
        label,domains,meta,dock=CATALOG[k]
        if k=="work_mode": self.values[k]={0:"both",1:"vacuum",2:"mop",3:"vacuum_then_mop"}[self.provider.state["mode"]]
        if k=="water_flow": self.values[k]={1:"low",2:"medium",3:"high",4:"ultra"}[self.provider.state["water"]]
        return {"key":k,"label":label,"kind":domains[0],"dock_only":dock,"idle_only":k in IDLE_ONLY,"status":"simulated",**meta,**({"value":self.values[k]} if domains[0]!="button" else {})}
    async def execute(self,key,value):
        if key in SIM_DIRECT: return await send_direct(self,key,value)
        d=self.get(key); validate_value(d,value)
        if key in ("empty","wash","dry"): await self.provider.execute(key,{})
        elif key=="clean_base":
            self.provider.state["station"]="selfCleaning"; self.provider.started=self.provider.clock()
        elif key=="relocate": self.provider.state["relocation"]="simulated"
        elif key.startswith("reset_"): self.provider.state[key]="simulated_reset"
        elif key=="work_mode": self.provider.state["mode"]={"both":0,"vacuum":1,"mop":2,"vacuum_then_mop":3}[value]
        elif key=="water_flow": self.provider.state["water"]={"low":1,"medium":2,"high":3,"ultra":4}[value]
        else: self.values[key]=value
