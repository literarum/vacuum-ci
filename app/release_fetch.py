"""Explicit GitHub release retrieval. Never executes or auto-trusts a downloaded package."""
import hashlib, json, re, tempfile, time
from pathlib import Path
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

REPO="literarum/vacuum-ci"
API=f"https://api.github.com/repos/{REPO}/releases/latest"
MAX=128*1024**2
HOSTS={"api.github.com","github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"}
class RestrictedRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        p=urlsplit(newurl)
        if p.scheme!="https" or p.hostname not in HOSTS or p.username or p.password or p.port not in (None,443):
            raise ValueError("Неожиданное перенаправление при загрузке релиза")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def opener():
    return build_opener(RestrictedRedirect())

def latest(client=None):
    client=client or opener()
    try:
        with client.open(Request(API,headers={"User-Agent":"Vacuum-Updater","Accept":"application/vnd.github+json"}),timeout=10) as response:
            raw=response.read(1024*1024+1)
    except HTTPError as exc:
        # A private repository or a repository without releases answers 404.
        raise ValueError("Релизы недоступны: репозиторий закрыт или в нём нет опубликованных релизов" if exc.code==404 else f"GitHub ответил ошибкой {exc.code}") from None
    except URLError:
        raise ValueError("Нет соединения с GitHub. Проверьте интернет и повторите") from None
    if len(raw)>1024*1024: raise ValueError("Слишком большой ответ о релизе")
    data=json.loads(raw)
    tag=data.get("tag_name","")
    if not isinstance(tag,str) or not re.fullmatch(r"v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}",tag) or data.get("draft") or data.get("prerelease"):
        raise ValueError("Стабильный релиз не найден")
    name=f"Vacuum-{tag}.zip"
    url=f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    assets=[x for x in data.get("assets",[]) if isinstance(x,dict) and x.get("name")==name and x.get("browser_download_url")==url]
    if len(assets)!=1 or type(assets[0].get("size")) is not int or not 0<assets[0]["size"]<=MAX:
        raise ValueError("В релизе нет подходящего архива")
    return {"tag":tag,"url":url,"size":assets[0]["size"]}

def version_tuple(tag):
    if not re.fullmatch(r"v[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}",tag): raise ValueError("Неверный номер версии")
    return tuple(map(int,tag[1:].split(".")))

def download_and_prepare(root,release,digest,client=None):
    from update_manager import prepare_update
    tag=release["tag"]; version_tuple(tag)
    expected=f"https://github.com/{REPO}/releases/download/{tag}/Vacuum-{tag}.zip"
    if release["url"]!=expected or type(release["size"]) is not int or not 0<release["size"]<=MAX: raise ValueError("Неверные данные релиза")
    if not re.fullmatch(r"[0-9a-fA-F]{64}",digest): raise ValueError("Нужна SHA-256 из независимого доверенного источника")
    client=client or opener(); deadline=time.monotonic()+180
    with tempfile.TemporaryDirectory(prefix="vacuum-download-") as temp:
        path=Path(temp)/"release.zip"
        h=hashlib.sha256();size=0
        with client.open(Request(expected,headers={"User-Agent":"Vacuum-Updater"}),timeout=15) as response,path.open("xb") as out:
            while True:
                if time.monotonic()>deadline: raise TimeoutError("Превышено время загрузки")
                chunk=response.read(256*1024)
                if not chunk:break
                size+=len(chunk)
                if size>release["size"] or size>MAX:raise ValueError("Размер загрузки превышает ожидаемый")
                h.update(chunk);out.write(chunk)
        if size!=release["size"] or h.hexdigest()!=digest.lower(): raise ValueError("Скачанный файл не совпадает с SHA-256")
        return prepare_update(root,path,digest,copy_data=True)
