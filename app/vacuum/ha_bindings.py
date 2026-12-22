"""Find Home Assistant entities for station controls and sensors from their names.

v0.36.0: Vacuum binds them by itself, in the background (setup.auto_bind): only unambiguous
matches, only empty fields, never a field the person chose by hand. The person can still
correct everything in «Док-станция» → «Изменить». Entities that belong to the chosen robot (same
object-id stem) are preferred; an ambiguous match is left empty rather than guessed. Keys follow
the entity names of Home Assistant's ECOVACS integration (button.<robot>_empty_dustbin,
_wash_mop, _dry_mop, _clean_base, sensor.<robot>_station_state, _battery, ...)."""
import re
from .controls import CATALOG
from .station import SENSORS

CONTROL_FIELDS={"empty":("button",("empty",)),"wash":("button",("wash_mop","mop_wash","wash")),
                "dry":("button",("dry",)),"clean_base":("button",("station_clean","self_clean","clean_base","base_clean")),
                "wash_interval":("number",("wash_interval","washing_interval","wash_frequency","washing_frequency")),
                "water_flow":(("select","number"),("water_flow","water_amount","water_level")),
                "clean_count":("number",("clean_count","cleaning_count","cleaning_times","clean_times")),
                "scrub_mode":("select",("scrub","sweep_mode","sweep_type","mopping_mode","mop_mode")),
                "mop_wash_mode":("select",("wash_mode","washing_mode","wash_intensity","washing_intensity")),
                "hot_water_wash":("switch",("hot_water","hot_wash","warm_water")),
                "empty_frequency":("select",("empty_freq","emptying_freq","auto_empty_freq")),
                "auto_empty":("switch",("auto_empty",)),"continuous":("switch",("continuous","resume_after_charg")),
                # v0.40: the robot settings missions change by themselves (work mode for the survey,
                # carpets, edges) and the rest of the ECOVACS integration's entities — named after
                # Home Assistant's ecovacs switch/select/number/button keys and their English names.
                "work_mode":("select",("work_mode",)),"carpet_boost":("switch",("carpet_auto","carpet_boost","auto_boost")),
                "border_switch":("switch",("border_switch",)),"border_spin":("switch",("border_spin",)),
                "advanced":("switch",("advanced_mode",)),"child_lock":("switch",("child_lock",)),
                "clean_preference":("switch",("clean_preference",)),"true_detect":("switch",("true_detect",)),
                "move_up_warning":("switch",("move_up_warning",)),"cross_map_border_warning":("switch",("cross_map_border",)),
                "safe_protect":("switch",("safe_protect",)),"efficiency":("select",("efficiency",)),
                "volume":("number",("volume",)),"relocate":("button",("relocate",)),"active_map":("select",("active_map",)),
                "reset_filter":("button",("reset_filter",)),"reset_brush":("button",("reset_main_brush",)),
                "reset_side_brush":("button",("reset_side_brush",)),"reset_mop":("button",("reset_round_mop","reset_mop"))}
SENSOR_KEYS={"clean_water":("clean_water","fresh_water","water_tank"),"dirty_water":("dirty_water","waste_water","sewage"),
             "dust_bag":("dust_bag",),"tray":("tray",),"detergent":("detergent",),"charging":("charging",),
             "temperature":("temperature",),"mop_life":("mop_life","mop_lifespan","lifespan_mop"),
             "bag_life":("bag_life","dust_bag_lifespan","lifespan_dust_bag")}
EXTRA={"station":("sensor",("station_state","station_status","station")),"battery":("sensor",("battery",))}

def _stem(entity): return entity.split(".",1)[1] if "." in entity else entity

def entities(states):
    out=[]
    for x in states if isinstance(states,list) else []:
        if not isinstance(x,dict) or not isinstance(x.get("entity_id"),str): continue
        if not re.fullmatch(r"[a-z_]+\.[a-z0-9_]+",x["entity_id"]): continue
        a=x.get("attributes") if isinstance(x.get("attributes"),dict) else {}
        out.append({"id":x["entity_id"],"name":str(a.get("friendly_name") or x["entity_id"])[:100]})
    return out

LIFE=("bag_life","mop_life")

def _pick(cands,keys,stem,lifespan=False):
    """First keyword with exactly one candidate (robot's own entities first). A fill level is
    never a part's lifespan (sensor.<robot>_dust_bag_lifespan is not the dust bag)."""
    if not lifespan: cands=[c for c in cands if "lifespan" not in c["id"]]
    for pool in ([c for c in cands if stem and stem in c["id"]],cands):
        for k in keys:
            hits=[c for c in pool if k in _stem(c["id"])]
            if len(hits)==1: return hits[0]["id"]
            if len(hits)>1: return ""          # ambiguous: let the user choose
    return ""

def suggest(states,robot):
    stem=_stem(robot)
    ents=[dict(e,own=bool(stem) and stem in e["id"]) for e in entities(states)]
    ents.sort(key=lambda e:not e["own"])          # the robot's own entities first in every list
    def domain(*ds): return [e for e in ents if e["id"].split(".")[0] in ds]
    controls={}; sensors={}; options={}
    for key,(dom,keys) in CONTROL_FIELDS.items():
        doms=[d for d in (dom if isinstance(dom,tuple) else (dom,)) if key in CATALOG and d in CATALOG[key][1]]
        if not doms: continue
        options["control:"+key]=domain(*doms)[:200]; controls[key]=""
        for d in doms:                              # first domain with a clear match wins (select before number)
            controls[key]=_pick(domain(d),keys,stem,key.startswith("reset_"))   # reset buttons are named «…_lifespan»
            if controls[key]: break
    sensor_pool=domain("sensor","binary_sensor")
    for key,keys in SENSOR_KEYS.items():
        options["sensor:"+key]=sensor_pool[:200]; sensors[key]=_pick(sensor_pool,keys,stem,key in LIFE)
    station_pool=domain("sensor"); options["station"]=station_pool[:200]
    station=_pick(station_pool,EXTRA["station"][1],stem)
    for key,value in list(sensors.items()):     # one entity, one meaning
        if value and list(sensors.values()).count(value)>1: sensors[key]=""
    if station in sensors.values(): station=""
    battery=_pick(station_pool,EXTRA["battery"][1],stem)
    options["battery"]=station_pool[:200]
    labels={**{"control:"+k:CATALOG[k][0] for k in CONTROL_FIELDS if k in CATALOG},**{"sensor:"+k:v for k,v in SENSORS.items()},
            "station":"Состояние станции","battery":"Отдельный датчик заряда"}
    return {"controls":controls,"sensors":sensors,"station":station,"battery":battery,"options":options,"labels":labels}
