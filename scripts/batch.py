"""Durable six-seat coordinator. Only the owner launches sessions; the CLI reserves and verifies work."""
import argparse, collections, hashlib, json, os, re, secrets, shutil, sqlite3, sys
from pathlib import Path
from contextlib import contextmanager

HOME = Path(os.getenv("REELS_HOME", r"D:\ReelsBatch\studio")).resolve()
SKILL = Path(__file__).resolve().parents[1]
EXT = {".mp4",".mov",".m4v",".mkv",".webm",".avi",".mts",".m2ts",".mpg",".mpeg",".wmv",".ts",".3gp",".mxf"}
ACTIVE = ("reserved","running","published")
LIMIT = 6
def require(condition, message):
    if not condition: raise ValueError(message)

def digest(file):
    with Path(file).open("rb") as f: return hashlib.file_digest(f, "sha256").hexdigest()

def fingerprint(file):
    s = file.stat()
    return f"{s.st_size}:{s.st_mtime_ns}:{s.st_ctime_ns}:{s.st_ino}"

def tag(text):
    return hashlib.sha256(text.encode()).hexdigest()[:18]

def rows(db):
    return [dict(row) for row in db.execute("SELECT * FROM jobs ORDER BY rowid")]

def active(db, token):
    r = db.execute("SELECT * FROM jobs WHERE token=?", (token,)).fetchone()
    require(r and r["state"] in ACTIVE, "inactive, stale or unknown job token")
    return dict(r)

@contextmanager
def ledger(file, new=False):
    require(new or file.is_file(),"batch database not found")
    db = sqlite3.connect(file, timeout=90)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            if new:
                db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, source TEXT, signature TEXT, src_hash TEXT,
                    output TEXT, work TEXT, state TEXT, attempts INTEGER DEFAULT 0,
                    token TEXT UNIQUE, owner TEXT, error TEXT, result TEXT, saved TEXT,
                    visible REAL, present INTEGER DEFAULT 1)""")
            yield db
    finally: db.close()

def files(root, out):
    skip = {"成片","已完成","node_modules","__pycache__","$recycle.bin","system volume information"}
    for base, dirs, names in os.walk(root, followlinks=False):
        base=Path(base)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in skip
                         and not (base/d).is_symlink() and not os.path.isjunction(base/d)
                         and (base/d).resolve() not in (out,HOME))
        for name in sorted(names,key=lambda x:re.sub(r"\d+",lambda m:m[0].zfill(12),x.casefold())):
            f=base/name
            if f.is_symlink() or name.startswith((".","~")) or f.suffix.lower() not in EXT: continue
            if re.search(r"_Reels(?:_\d+)?$",f.stem,re.I): continue
            yield f

def name_for(path, used):
    n=1
    while True:
        candidate = path if n==1 else path.with_stem(path.stem+"_"+str(n))
        if str(candidate).casefold() not in used and not candidate.exists(): return candidate
        n+=1

def scan(a):
    root=Path(a.folder).resolve(strict=True)
    require(root.is_dir(),"input must be a directory")
    out=Path(a.out).resolve() if a.out else root.parent/"成片"
    require(out!=root and not root.is_relative_to(HOME/"batches"),"invalid input/output location")
    base=HOME/"batches"/tag(os.path.normcase(str(root))+"|"+os.path.normcase(str(out)))
    base.mkdir(exist_ok=True,parents=True)
    file=base/"jobs.sqlite"
    with ledger(file,True) as db:
        db.execute("CREATE TABLE IF NOT EXISTS exclusions (path TEXT PRIMARY KEY)")
        if a.clear_excludes:
            db.execute("DELETE FROM exclusions")
        db.executemany("INSERT OR IGNORE INTO exclusions(path) VALUES(?)",[(str(Path(p).resolve()),) for p in a.exclude])
        exclude={Path(r[0]) for r in db.execute("SELECT path FROM exclusions")}
        old=rows(db)
    cache={(os.path.normcase(j['source']),j['signature']):j['src_hash'] for j in old}
    seen=[]
    for f in files(root,out):
        if f in exclude or exclude.intersection(f.parents): continue
        sig=fingerprint(f); key=os.path.normcase(str(f))
        h=cache.get((key,sig)) or digest(f)
        require(sig==fingerprint(f),f"file changed during scan, rescan: {f}")
        seen.append((f,sig,h,tag(key+'|'+h)))
    with ledger(file) as db:
        old={r['id']:r for r in rows(db)}
        used={r["output"].casefold() for r in old.values()}
        db.execute("UPDATE jobs SET present=0")
        for f,sig,h,id in seen:
            j=old.get(id)
            desired=out/f.relative_to(root).parent/(f.stem+"_Reels.mp4")
            if not j:
                dst=name_for(desired,used)
                used.add(str(dst).casefold())
                db.execute("INSERT INTO jobs (id,source,signature,src_hash,output,work,state) VALUES(?,?,?,?,?,?,'pending')",
                           (id,str(f),sig,h,str(dst),str(base/id)))
                continue
            db.execute("UPDATE jobs SET present=1,signature=? WHERE id=?",(sig,id))
            if j["state"]=="done":
                v=Path(j['output'])
                intact = v.is_file() and (fingerprint(v)==j['saved'] or digest(v)==j['result'])
                if intact:
                    db.execute("UPDATE jobs SET saved=? WHERE id=?",(fingerprint(v),id))
                else:
                    used.discard(str(v).casefold())
                    dst=name_for(desired,used); used.add(str(dst).casefold())
                    db.execute("UPDATE jobs SET state='pending',attempts=0,output=?,result=NULL,saved=NULL WHERE id=?",(str(dst),id))
            if j['state']=='failed' and a.retry_failed:
                db.execute("UPDATE jobs SET state='pending',attempts=0 WHERE id=?",(id,))
        return dict(db=str(file),home=str(HOME),source=str(root),output=str(out),excluded=sorted(map(str,exclude)),**status(db))

def summary(j):
    return {k:j[k] for k in ("id","source","work","output","state","attempts","token","owner","visible","error")}

def status(db, full=False):
    rec=[summary(j) for j in rows(db) if j['present'] or j['state'] in ACTIVE]
    busy=[j for j in rec if j['state'] in ACTIVE]
    return {"counts":dict(collections.Counter(j['state'] for j in rec)),"active":busy,
            "free":LIMIT-len(busy),**({"items":rec} if full else {})}

def claim(db,file,limit):
    # Reserve all vacant slots atomically even if two coordinators resume together.
    free=max(0,min(limit,status(db)['free']))
    busy={j["source"].casefold() for j in rows(db) if j["state"] in ACTIVE}
    jobs=[]
    for r in db.execute("SELECT * FROM jobs WHERE state='pending' AND present=1 ORDER BY attempts,rowid").fetchall():
        if len(jobs)>=free: break
        if r['source'].casefold() in busy: continue
        token=secrets.token_hex(10); w=Path(r['work']); w.mkdir(exist_ok=True,parents=True)
        db.execute("UPDATE jobs SET state='reserved',token=?,owner=NULL,attempts=attempts+1 WHERE id=?",(token,r['id']))
        j=active(db,token)
        info={**summary(j),'db':str(file),'home':str(HOME),'skill':str(SKILL),'sha256':j['src_hash']}
        spec=w/'job.json'
        spec.write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf8')
        msg=(f"独立单片任务 {token}。仅处理任务单 {spec} 中的一个视频。先用 UTF-8 阅读任务单与 "
             f"{SKILL / 'references' / 'worker.md'} 并按其完成。你是剪辑执行者，禁止再派发任务、扫描其他视频、创建会话或使用 Computer Use。"
             "直接看画面、听原声，不用任何外部转写接口或本地识别模型。按内容独立创作，输出原语言大字幕、保留原声、真人出镜至少60%的9:16成片，"
             "通过共享资源锁渲染和质检，执行 publish，核对后即结束。任务单内的 token 必须与本消息相同，若已失效则停止。")
        jobs.append({**summary(j),"prompt":msg})
        busy.add(r['source'].casefold())
    return dict(jobs=jobs,**status(db))

def check_source(j):
    path=Path(j['source'])
    require(path.is_file() and (fingerprint(path)==j['signature'] or digest(path)==j['src_hash']),"source changed, rescan")

def read_json(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))

def quality(j):
    w=Path(j['work']); v=w/'final.mp4'
    audit=read_json(w/'qa'/'audit.json'); review=read_json(w/'review.json')
    require(review.get("token")==j['token'] and review.get('sha256')==audit.get('sha256'),"review is for another attempt or file")
    n=review['frames']
    require(type(n) is int and n>0 and audit["ok"] is True and audit['frames']==n,"frame count or audit mismatch")
    require(all(review.get(k) is True for k in ("heard","captions","visuals","mix")),"missing listening or review")
    end=visible=0
    for a,b in review["visible"]:
        require(type(a) is type(b) is int and end<=a<b<=n,"invalid/overlapping face intervals")
        visible+=b-a; end=b
    require(visible*5>=n*3,"less than 60% visible")
    require(v.is_file() and digest(v)==audit['sha256'],"audit is stale, rerun after changes")
    return v,audit['sha256'],visible/n

def publish(file,token):
    with ledger(file) as db: j=active(db,token)
    if j['state']=="published":
        require(digest(j['output'])==j['result'],"published file was modified")
        return summary(j)
    check_source(j)
    v,h,ratio=quality(j); dst=Path(j['output']);dst.parent.mkdir(parents=True,exist_ok=True)
    tmp=dst.parent/(".reels-"+token+".partial")
    if tmp.exists():
        require(tmp.is_file() and not tmp.is_symlink() and digest(tmp)==h,"interrupted copy, inspect "+str(tmp))
    else:
        with v.open("rb") as src,tmp.open("xb") as dest:
            shutil.copyfileobj(src,dest,1024*1024)
        require(digest(tmp)==h,"copy verification failed")
    with ledger(file) as db:
        j=active(db,token)
        require(j["state"] in ("running","reserved"),"already published")
        check_source(j)
        if dst.exists() and dst.is_file() and digest(dst)==h:
            tmp.unlink()
        else:
            if dst.exists():
                dst=name_for(dst,{x['output'].casefold() for x in rows(db)})
            # Windows rename refuses replacement. Keep the temporary file on the target volume.
            if os.name=="nt": os.rename(tmp,dst)
            else: os.link(tmp,dst); tmp.unlink()
        db.execute("UPDATE jobs SET state='published',output=?,result=?,saved=?,visible=? WHERE token=?",
                   (str(dst),h,fingerprint(dst),ratio,token))
        return summary(active(db,token))

def command(a):
    if a.cmd=='scan': return scan(a)
    file=Path(a.db).resolve()
    if a.cmd=='publish': return publish(file,a.token)
    with ledger(file) as db:
        if a.cmd=='status': return status(db,a.all)
        if a.cmd=='claim': return claim(db,file,a.limit)
        if a.cmd=='adopt':
            src=Path(a.source).resolve(strict=True); v=Path(a.video).resolve(strict=True)
            require(v!=src and v.is_file() and v.stat().st_size>0,"invalid prior deliverable")
            j=next((x for x in rows(db) if x['present'] and Path(x['source'])==src),None)
            require(j and j['state'] not in ACTIVE,"not found or active")
            require(j['state']!='done' or Path(j['output'])==v,"already completed with a different file")
            require(not any(Path(x['source'])==v or (x['id']!=j['id'] and Path(x['output'])==v) for x in rows(db)),"source or output already in use")
            check_source(j)
            db.execute("UPDATE jobs SET state='done',output=?,result=?,saved=?,error=NULL WHERE id=?",(str(v),digest(v),fingerprint(v),j['id']))
            return status(db)
        j=active(db,a.token)
        if a.cmd=='release':
            require(j['state']=='reserved' and not j['owner'],'can only release an undispatched reservation')
            db.execute("UPDATE jobs SET state='pending',attempts=attempts-1,token=NULL WHERE token=?",(a.token,))
            return status(db)
        if a.cmd=='bind':
            require(not j['owner'] or j['owner']==a.owner,"already bound")
            require(not any(x['owner']==a.owner and x['id']!=j['id'] and x['state'] in ACTIVE for x in rows(db)),"owner busy")
            db.execute("UPDATE jobs SET owner=?,state=CASE WHEN state='reserved' THEN 'running' ELSE state END WHERE token=?",(a.owner,a.token))
            return summary(active(db,a.token))
        reason=a.error
        if j['state']=='published':
            v=Path(j['output'])
            if v.is_file() and (fingerprint(v)==j['saved'] or digest(v)==j['result']):
                state='done';reason=None
            else:
                require(reason,"published output changed, verify then finish with --error")
                state='pending' if j['attempts']<2 else 'failed'
        else:
            require(reason,"no published result; confirm owner stopped and provide --error")
            state='pending' if j['attempts']<2 else 'failed'
        db.execute("UPDATE jobs SET state=?,error=?,owner=NULL,token=NULL WHERE token=?",(state,reason,a.token))
        return claim(db,file,a.fill) if a.fill else status(db)

def main():
    p=argparse.ArgumentParser(description=__doc__); s=p.add_subparsers(dest="cmd",required=True)
    q=s.add_parser("scan"); q.add_argument("folder");q.add_argument("--out");q.add_argument("--exclude",action="append",default=[]);q.add_argument("--clear-excludes",action="store_true");q.add_argument("--retry-failed",action='store_true')
    for name in ("status","claim","bind","publish","finish","adopt","release"):
        q=s.add_parser(name);q.add_argument("db")
        if name in ("bind","publish","finish","release"):q.add_argument("token")
        if name=="status":q.add_argument("--all",action="store_true")
        if name=="claim":q.add_argument("--limit",type=int,default=LIMIT)
        if name=="bind":q.add_argument("owner")
        if name=="finish":q.add_argument("--error");q.add_argument("--fill",type=int,default=0)
        if name=="adopt":q.add_argument("source");q.add_argument("video")
    sys.stdout.reconfigure(encoding="utf-8")
    try:print(json.dumps(command(p.parse_args()),ensure_ascii=False))
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as e:
        sys.exit(f"batch: {e}")
if __name__=="__main__": main()
