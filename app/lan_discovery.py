"""Explicit mDNS search for Home Assistant advertisements, not robot identification."""
import ipaddress, time
SERVICE="_home-assistant._tcp.local."

def candidate(info):
    port=info.port
    if type(port) is not int or not 1<=port<=65535:return []
    result=[]
    for value in info.parsed_addresses():
        try: ip=ipaddress.ip_address(value)
        except ValueError:continue
        if ip.version!=4 or not ip.is_private or ip.is_loopback or ip.is_unspecified or ip.is_multicast:continue
        result.append({"address":str(ip),"port":port,"name":str(info.name)[:160]})
    return result

def discover(seconds=3):
    from zeroconf import Zeroconf, ServiceBrowser
    from threading import Lock
    names=set();lock=Lock()
    class Listener:
        def add_service(self,zc,type_,name):
            with lock:
                if len(names)<32:names.add(name)
        def update_service(self,zc,type_,name):self.add_service(zc,type_,name)
        def remove_service(self,zc,type_,name):
            with lock:names.discard(name)
    z=Zeroconf();browser=None
    try:
        browser=ServiceBrowser(z,SERVICE,Listener())
        time.sleep(min(5,max(1,seconds)))
        with lock: snapshot=sorted(names)
        rows=[]
        for n in snapshot:
            info=z.get_service_info(SERVICE,n,timeout=300)
            if info:rows.extend(candidate(info))
        return list({(x["address"],x["port"]):x for x in rows}.values())[:32]
    finally:
        if browser:browser.cancel()
        z.close()

def main():
    import tkinter as tk
    from tkinter import ttk
    import threading,queue
    root=tk.Tk();root.title("Vacuum · Поиск Home Assistant");root.minsize(530,320)
    frame=ttk.Frame(root,padding=18);frame.pack(fill="both",expand=True)
    status=tk.StringVar(value="Поиск объявлений mDNS…")
    ttk.Label(frame,textvariable=status,wraplength=480).pack(anchor="w")
    ttk.Label(frame,text="Не подтверждает подлинность сервера. Сверьте адрес с вашим Home Assistant до ввода токена.",wraplength=480).pack(anchor="w",pady=8)
    lst=tk.Listbox(frame,exportselection=False);lst.pack(fill="both",expand=True)
    rows=[];results=queue.Queue(maxsize=1)
    def copy():
        sel=lst.curselection()
        if sel:
            row=rows[sel[0]];root.clipboard_clear();root.clipboard_append(f'{row["address"]}:{row["port"]}')
            status.set("Адрес скопирован. Проверьте адрес и схему HTTP/HTTPS перед настройкой.")
    ttk.Button(frame,text="Копировать адрес",command=copy).pack(anchor="w",pady=8)
    def work():
        try:results.put((True,discover()))
        except Exception as exc:results.put((False,type(exc).__name__))
    threading.Thread(target=work,daemon=True).start()
    def poll():
        try:ok,result=results.get_nowait()
        except queue.Empty:root.after(150,poll);return
        if not ok:status.set("Поиск недоступен: "+result);return
        rows.extend(result)
        for row in rows:lst.insert("end",f'{row["address"]}:{row["port"]} · {row["name"]}')
        status.set(f"Найдено объявлений: {len(rows)}. Не найдено не означает отсутствие сервера.")
    root.after(150,poll);root.mainloop()

if __name__=="__main__":main()
