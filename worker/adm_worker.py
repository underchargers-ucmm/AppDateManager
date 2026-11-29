#!/usr/bin/env python3
"""Local release worker. Only use trusted checkouts and configs."""
import argparse, contextlib, fcntl, hashlib, json, os, pathlib, re, sqlite3, subprocess, time
ROOT=pathlib.Path.home()/"Library/Application Support/com.underchargers.appdatemanager"
ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
def db():
    c=sqlite3.connect(ROOT/"jobs.sqlite",timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, project TEXT, sha TEXT, kind TEXT, state TEXT, detail TEXT, UNIQUE(project,sha,kind))")
    return c
def cmd(cwd, args, timeout=1800):
    if not isinstance(args,list) or not args or not all(isinstance(x,str) and x for x in args): raise ValueError("Invalid command")
    p=subprocess.run(args,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=timeout,check=False)
    if p.returncode: raise RuntimeError(f"{args[0]} failed ({p.returncode})")
    return p.stdout.strip()
def fingerprint(cwd):
    data=json.loads(cmd(cwd,["npx","--no-install","expo-updates","fingerprint:generate","--platform","android"]))
    value=data.get("hash")
    if not isinstance(value,str) or not re.fullmatch(r"[a-fA-F0-9]{40,64}",value): raise ValueError("Missing native fingerprint")
    return value
def cert(cwd,apk,tool):
    result=cmd(cwd,[tool,"verify","--print-certs",str(apk)])
    values=re.findall(r"Signer #\d+ certificate SHA-256 digest:\s*([a-fA-F0-9:]+)",result)
    if len(values)!=1: raise ValueError("Expected exactly one APK signer")
    return values[0].replace(":","").lower()
def identity(cwd):
    data=json.loads(cmd(cwd,["npx","--no-install","expo","config","--type","public","--json"]))
    return {"project":data.get("extra",{}).get("eas",{}).get("projectId"),"package":data.get("android",{}).get("package"),"url":data.get("updates",{}).get("url"),"runtime":data.get("android",{}).get("runtimeVersion",data.get("runtimeVersion"))}
def keychain_get(account):
    return cmd(ROOT,["security","find-generic-password","-s","AppDateManager","-a",account,"-w"],30)
def tick(p):
    cwd=pathlib.Path(p["path"]).resolve()
    branch=p.get("branch","main")
    if branch.startswith("-"): raise ValueError("Invalid branch")
    cmd(cwd,["git","check-ref-format","--branch",branch])
    if cmd(cwd,["git","status","--porcelain"]): raise ValueError("Dirty checkout")
    cmd(cwd,["git","fetch","--no-tags","origin","refs/heads/"+branch])
    sha=cmd(cwd,["git","rev-parse","FETCH_HEAD"])
    key=str(cwd)
    with db() as c:
        if c.execute("SELECT 1 FROM jobs WHERE project=? AND sha=? AND state IN ('success','running','uncertain')",(key,sha)).fetchone(): return
    cmd(cwd,["git","checkout","--detach",sha])
    cmd(cwd,p["prepare"])
    cmd(cwd,p["test"])
    if cmd(cwd,["git","status","--porcelain"]): raise ValueError("Validation modified checkout")
    native=fingerprint(cwd) if p.get("expo") else None
    baseline=p.get("baseline",{})
    ident=identity(cwd) if p.get("expo") else {}
    compatible=bool(native and native==baseline.get("fingerprint") and ident==baseline.get("identity") and all(ident.get(k) for k in ("project","package","url","runtime")) and ident.get("runtime")=={"policy":"fingerprint"} and p.get("channel")==baseline.get("channel"))
    kind="ota" if compatible and p.get("auto_ota") else "native"
    with db() as c:
        c.execute("INSERT INTO jobs(project,sha,kind,state,detail) VALUES(?,?,?,'running','') ON CONFLICT(project,sha,kind) DO UPDATE SET state='running',detail=''",(key,sha,kind))
    try:
        if kind=="ota":
            channel=p["channel"]
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*",channel): raise ValueError("Invalid channel")
            # Recheck after tests; EAS resolves fingerprint runtime independently.
            if fingerprint(cwd)!=native or identity(cwd)!=ident: raise ValueError("Runtime changed")
            env=os.environ.copy()
            if p.get("expo_token_account"): env["EXPO_TOKEN"]=keychain_get(p["expo_token_account"])
            subprocess.run(["npx","--no-install","eas","update","--channel",channel,"--platform","android","--message",sha,"--non-interactive"],cwd=cwd,env=env,check=True,timeout=1800)
            detail="EAS command completed; verify remote receipt"
        else:
            cmd(cwd,p["build"])
            apk=(cwd/p["apk"]).resolve()
            if not apk.is_file(): raise ValueError("APK missing")
            actual=cert(cwd,apk,p["apksigner"])
            if actual!=p["certificate_sha256"].replace(":","").lower(): raise ValueError("Signing identity mismatch")
            dest=ROOT/"artifacts"/hashlib.sha256(key.encode()).hexdigest()[:16]/sha
            dest.mkdir(parents=True,exist_ok=True)
            import shutil
            shutil.copy2(apk,dest/apk.name)
            detail=str(dest/apk.name)
        state="success"
    except Exception as e:
        state="uncertain" if kind=="ota" else "failed"
        detail=type(e).__name__+": "+str(e)
    with db() as c: c.execute("UPDATE jobs SET state=?,detail=? WHERE project=? AND sha=? AND kind=?",(state,detail,key,sha,kind))
def main():
    a=argparse.ArgumentParser(); a.add_argument("--config",required=True); a.add_argument("--once",action="store_true"); args=a.parse_args()
    with open(ROOT/"worker.lock","a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with db() as c: c.execute("UPDATE jobs SET state='uncertain' WHERE state='running'")
        while True:
            for p in json.loads(pathlib.Path(args.config).read_text()):
                if not p.get("enabled"): continue
                try: tick(p)
                except Exception as e: print(type(e).__name__,str(e),flush=True)
            if args.once: break
            time.sleep(60)
if __name__=="__main__": main()
