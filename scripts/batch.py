"""Dry-run, reserve and roll a fixed local video batch. This script does not open chats."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import unicodedata
import uuid
from gate import guard

TOOLS=Path(__file__).resolve().parent
WORK='.reels-work'
MEDIA={'.mp4','.mov','.m4v','.mkv','.webm','.avi','.mts'}
IGNORE={'cache','__pycache__','node_modules','tmp','temp','output','outputs','export','exports','renders','proxy','proxies','成片','导出','已包装','素材库'}
GENERATED=re.compile(r'(?i)(?:^|[ _.-])(?:reels?(?:[_ -][a-z]{2,5})?|final|preview|render|draft|proxy|cut|成片|包装后)(?:[ _.-](?:v?\d+|final|copy))?$')
BUSY={'launching','running','delivered'}
CTA={'he':'שלחו לי PDF בפרטי וקבלו את הקובץ','ar':'ارسل لي PDF على الخاص وخذ الملف'}
def read(p):
    return Path(p).read_text(encoding='utf-8-sig')
def data(p):return json.loads(read(p))
def save(p,obj):
    tmp=p.with_name(p.name+'.'+uuid.uuid4().hex+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(tmp,p)
def show(r):
    # ASCII escapes in redirected JSON keep paths intact across GBK and UTF-8 shells.
    print(json.dumps(r,ensure_ascii=not sys.stdout.isatty(),indent=2))
def key(s):
    return [((0,int(x)) if x.isdecimal() else (1,x.casefold())) for x in re.split(r'(\d+)',str(s))]
def slug(s):
    s=unicodedata.normalize('NFC',s).strip(' .')
    s=re.sub(r'[\s<>:"/\\|?*\x00-\x1f]+','_',s)
    return s if s else 'reel'
def hashname(s):return hashlib.sha256(s.encode('utf8')).hexdigest()[:10]
def signature(p):
    stat=p.stat()
    return [stat.st_size,stat.st_mtime_ns]
def scan(root):
    files=[]
    for here,dirs,names in os.walk(root,followlinks=False):
        dirs[:]=[d for d in dirs if not d.startswith('.') and d.casefold() not in IGNORE
                 and not (Path(here)/d).is_symlink() and not getattr(Path(here)/d,'is_junction',lambda:False)()]
        for name in names:
            path=Path(here)/name
            if (not name.startswith(('.', '~')) and path.suffix.lower() in MEDIA and not path.is_symlink()
                    and not GENERATED.search(path.stem) and path.is_file()):
                files.append(path)
    return sorted(files,key=lambda p:(key(p.relative_to(root)),str(p)))
def slots(manifest):
    work=sum(j['state'] in BUSY for j in manifest['jobs'])
    return max(0,manifest['parallel']-work)
def details(batch,manifest):
    return {'manifest':str(batch),'total':len(manifest['jobs']),'parallel':manifest['parallel'],
            'slots':slots(manifest),'jobs':[{k:j.get(k) for k in ['id','state','thread','job','source','output']} for j in manifest['jobs']]}
def reserve(a):
    root=a.root.resolve(strict=True)
    if not root.is_dir():raise ValueError('Root must be a directory')
    if a.limit<=0 or a.parallel<=0:raise ValueError('Use positive limits')
    if not re.fullmatch('[a-zA-Z]{2,5}',a.lang):raise ValueError('Use a short locale code or auto')
    a.lang=a.lang.casefold()
    if a.commit and (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,55}',a.commit)):raise ValueError('Invalid batch ID')
    shared=root/WORK
    if a.commit:
        shared.mkdir(exist_ok=True)
        if os.name=='nt':
            import ctypes
            api=ctypes.windll.kernel32
            flags=api.GetFileAttributesW(str(shared))
            if flags!=-1:api.SetFileAttributesW(str(shared),flags|2)
        with guard(shared/'plan.lock'):return plan(root,shared,a)
    return plan(root,shared,a)

def plan(root,shared,a):
    session=shared/(a.commit or 'DRY_RUN')
    manifest=session/'batch.json'
    if a.commit and manifest.is_file():
        prior=data(manifest)
        return dict(resumed=True,**details(manifest,prior))
    if a.commit and session.exists():raise ValueError('Incomplete plan folder. Inspect it before creating a new ID.')
    held=set()
    for old in shared.glob('*/batch.json'):
        for j in data(old)['jobs']:
            if j['state'] not in ('done','released'):
                held.add(Path(j['source']).resolve())
    allfiles=scan(root)
    if a.file:
        chosen=[(root/p).resolve(strict=True) for p in a.file]
        if len(set(chosen))!=len(chosen) or not set(chosen).issubset(allfiles):
            raise ValueError('Named selection must contain distinct original videos inside the root')
        src=chosen
    else:src=allfiles
    names=Counter(slug(p.stem).casefold() for p in allfiles)
    suffix=re.compile(r'_reels(?:_[a-z]{2,5})?(?:_v?\d+)?$')
    existing=set()
    for p in root.iterdir():
        if p.is_file() and p.suffix.lower() in MEDIA:
            name=slug(p.stem).casefold()
            match=suffix.search(name)
            if match:existing.add(name[:match.start()])
    lib=a.lib or os.getenv('REELS_SHARED_LIB')
    if lib:
        lib=Path(lib).resolve(strict=True)
        if not lib.is_dir():raise ValueError('A library directory is required')
    else:
        lib=shared/'lib' if (shared/'lib').is_dir() else None
    base={'root':str(root),'manifest':str(manifest),'shared':str(shared),'gate':str((a.gate_root or shared/'render-queue').resolve()),
          'lib':str(lib) if lib else None,'scripts':str(TOOLS),'language':a.lang,'cta':a.cta or CTA.get(a.lang),
          'model':'gpt-6.3-astra','thinking':'high','brief':a.brief or ''}
    lane={}
    if a.lanes:
        lane=data(a.lanes)
        if not isinstance(lane,dict):raise ValueError('Supply an object keyed by source-relative path')
    desc=[];skipped=Counter()
    for p in src:
        rel=p.relative_to(root).as_posix()
        title=slug(p.stem)
        if names[title.casefold()]>1:title=title+'_'+hashname(rel)
        out=root/(title+'_Reels'+('_'+a.lang.upper() if a.lang!='auto' else '')+'.mp4')
        if p in held:
            skipped['reserved']+=1
            continue
        if title.casefold() in existing or out.exists():
            skipped['existing']+=1
            continue
        if not p.stat().st_size:
            skipped['empty']+=1
            continue
        ident=f'{len(desc)+1:03d}_'+hashname(rel)
        job=session/ident/'job.json'
        desc.append(dict(base,id=ident,job=str(job),source=str(p),output=str(out),signature=signature(p),lane=lane.get(rel,'')))
        if not a.all and len(desc)>=a.limit:break
    if len({d['output'].casefold() for d in desc})!=len(desc):raise ValueError('Output name collision. Resolve ambiguous filenames before dispatch.')
    plan0={'batch':session.name,'root':str(root),'parallel':min(a.parallel,len(desc)),
           'jobs':[dict({k:j[k] for k in ('id','job','source','output')},state='pending') for j in desc]}
    stats={'dry_run':not bool(a.commit),'skipped_while_selecting':dict(skipped),'free_GiB':round(shutil.disk_usage(root).free/2**30,2),
           'lib':base['lib'],'ffmpeg':shutil.which('ffmpeg'),'ffprobe':shutil.which('ffprobe')}
    if a.commit and desc:
        session.mkdir()
        for j in desc:
            spec=Path(j['job'])
            spec.parent.mkdir()
            (spec.parent/'tmp').mkdir()
            save(spec,j)
        save(manifest,plan0)
    return dict(stats,**details(manifest,plan0))

def dispatch(a):
    path=a.manifest.resolve(strict=True)
    root=path.parents[1]
    lock=root/'plan.lock'
    with guard(lock):
        m=data(path)
        if a.action=='status':return details(path,m)
        free=slots(m); take=[]
        for row in m['jobs']:
            if not free:break
            if row['state']!='pending':continue
            j=data(row['job'])
            if Path(j['output']).exists() or signature(Path(j['source']))!=j['signature']:
                raise ValueError('Source changed or output appeared after planning. Review '+row['job'])
            row['state']='launching'
            free-=1
            take.append({'id':j['id'],'source':j['source'],'job':j['job'],'model':j['model'],'thinking':j['thinking'],
                         'prompt':worker_prompt(j)})
        save(path,m)
        return {'launch':take,'remaining_pending':sum(r['state']=='pending' for r in m['jobs'])}

def worker_prompt(j):
    return (f"用户要求的独立剪辑会话。仅处理分配的这一条原片，工作目录为 {Path(j['job']).parent}。"
            f"请按 {TOOLS.parent/'SKILL.md'} 的单片流程，先读 {j['job']}。"
            "不再选片、不开子会话、不修改其他项目。不使用 computer use、外部转写或任何本地识别模型。"
            "用自身模型看听原片，逐句校对并按内容独立设计，保留原声，9:16，露脸至少30%，私信提示首尾常驻。"
            "共享依赖，所有重任务通过该 Skill 的 gate.py 排队。依据 job.json 的具体要求剪片、验收、发布到指定本地路径。"
            "不用对外上传，用户仅需该成片链接和重要的还原说明。")


def hashfile(p):
    with Path(p).open('rb') as f:
        h=hashlib.sha256()
        for chunk in iter(lambda:f.read(512*1024),b''):h.update(chunk)
        return h.hexdigest()

def publish(a,j):
    directory=Path(j['job']).parent
    cut=data(directory/'cut.json')
    qa=data(directory/'qa/qa.json')
    if qa.get('cut_sha256')!=hashfile(directory/'cut.json'):raise ValueError('The cut report changed. Recheck the staged export.')
    src=Path(j['source']).resolve()
    target=Path(j['output'])
    staged=(directory/cut['output']).resolve()
    if not staged.is_relative_to(directory) or staged.suffix.lower()!='.mp4' or staged!=Path(qa['file']).resolve():
        raise ValueError('Check your staged MP4 inside this job and its QA result')
    if (directory/cut['source']).resolve()!=src or signature(src)!=j['signature']:
        raise ValueError('Wrong or modified original')
    if qa['review'] and not a.review_note:raise ValueError('Resolve QA flags or record the specific manual check with --review-note')
    if (qa['v']['width'],qa['v']['height'])!=(1080,1920) or qa['picture']['planned_speaker_pct']<30:
        raise ValueError('Verify resolution and face duration')
    for k in ['topic_zh','style_zh','keep_src_frames','face_intervals','cta','cta_box','transcript']:
        if not cut.get(k):raise ValueError('Missing '+k)
    if j['cta'] and j['cta']!=cut['cta']:raise ValueError('CTA differs from the approved copy')
    if not (directory/cut['transcript']).is_file():raise FileNotFoundError(cut['transcript'])
    if target.exists():
        if staged.exists() or hashfile(target)!=qa['sha256']:raise FileExistsError(str(target))
    else:
        if hashfile(staged)!=qa['sha256']:raise ValueError('Rerun verification after rendering')
        # Windows rename and POSIX hardlink creation both fail on an existing destination.
        if os.name=='nt':os.rename(staged,target)
        else:
            os.link(staged,target)
            staged.unlink()
    result=dict(cut,source=str(src),output=str(target),duration=qa['duration'],sha256=qa['sha256'],
                reviewed=a.review_note or '',verification=str(directory/'qa/qa.json'))
    save(directory/'done.json',result)
    return {'output':str(target),'duration':qa['duration'],'sha256':qa['sha256']}

def change(a):
    spec=a.job.resolve(strict=True)
    j=data(spec)
    path=Path(j['manifest'])
    with guard(path.parents[1]/'plan.lock'):
        m=data(path)
        row=next(r for r in m['jobs'] if r['id']==j['id'] and Path(r['job']).resolve()==spec)
        if any(row[k]!=j[k] for k in ('source','output')):raise ValueError('Manifest and job paths disagree')
        state=row['state'];ret={}
        if a.action=='start':
            if state=='running' and row.get('thread')==a.thread:return row
            if state not in ['launching','delivered']:raise ValueError(state)
            if state!='delivered':row['state']='running'
            row['thread']=a.thread
        elif a.action=='publish':
            if state not in ['launching','running','delivered']:raise ValueError(state)
            ret=publish(a,j)
            row['state']='delivered'
        elif a.action=='close':
            if state not in ['delivered','done']:raise ValueError(state)
            final=data(spec.parent/'done.json')
            if hashfile(row['output'])!=final['sha256']:raise ValueError('Output changed after verification')
            row['state']='done'
        elif a.action in ['retry','release']:
            if state in ['done','released','delivered'] or Path(j['output']).exists():raise ValueError('Already completed or released')
            row['state']='pending' if a.action=='retry' else 'released'
            row.pop('thread',None)
        save(path,m)
        return dict(ret,id=j['id'],state=row['state'],slots=slots(m))

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    sub=ap.add_subparsers(dest='action',required=True)
    p=sub.add_parser('plan',help='Read-only unless --commit ID is set')
    p.add_argument('root',type=Path)
    p.add_argument('--commit',metavar='ID',help='Stable identifier. Repeating it resumes the existing manifest.')
    n=p.add_mutually_exclusive_group()
    n.add_argument('--limit',type=int,default=6,help='Total number of new items, default 6')
    n.add_argument('--all',action='store_true',help='Select all eligible sources only when explicitly requested')
    p.add_argument('--parallel',type=int,default=6)
    p.add_argument('--lang',default='auto',help='he, ar, auto or a locale code selected for the batch')
    p.add_argument('--cta',help='Exact call to action, defaults for he and ar')
    p.add_argument('--file',action='append',help='Repeat for named inputs relative to root')
    p.add_argument('--brief',help='Instructions and reference paths approved by the user')
    p.add_argument('--lanes',type=Path,help='Optional JSON creative directions by source relative path')
    p.add_argument('--lib',type=Path,help='Read-only shared Python modules')
    p.add_argument('--gate-root',type=Path,help='One gate shared by several folders on the same PC')
    for act in ('take','status'):
        sub.add_parser(act).add_argument('manifest',type=Path)
    for act in ('start','publish','close','retry','release'):
        s=sub.add_parser(act)
        s.add_argument('job',type=Path)
        if act=='start':s.add_argument('thread',help='Actual thread id or local for single-session work')
        if act=='publish':s.add_argument('--review-note')
    a=ap.parse_args()
    if a.action=='plan':r=reserve(a)
    elif a.action in ['take','status']:r=dispatch(a)
    else:r=change(a)
    show(r)

if __name__=='__main__':
    sys.dont_write_bytecode=True
    main()
