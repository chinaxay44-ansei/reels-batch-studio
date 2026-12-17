"""Serialize heavy renders with FIFO tickets and OS-owned, crash-releasing locks."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

if os.name=='nt':
    import msvcrt
else:
    import fcntl


def try_lock(f):
    f.seek(0)
    try:
        if os.name=='nt':
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        else:
            fcntl.flock(f,fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def unlock(f):
    f.seek(0)
    if os.name=='nt':
        msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
    else:
        fcntl.flock(f,fcntl.LOCK_UN)


@contextlib.contextmanager
def guard(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with open(path,'a+b',buffering=0) as f:
        if f.tell()==0:f.write(b'1')
        while not try_lock(f):time.sleep(.07)
        try:yield
        finally:unlock(f)


def event(root,ticket,job,stage,code=None):
    record=dict(t=time.time(),ticket=ticket,job=job,pid=os.getpid(),stage=stage)
    if code is not None:record['code']=code
    with (root/'events.jsonl').open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(record,ensure_ascii=False)+'\n')
    print(job,stage,ticket,code if code is not None else '',flush=True)


def is_live(path):
    # Every job holds its ticket even while waiting. OS releases it on exit.
    try:
        with path.open('r+b',buffering=0) as f:
            if not try_lock(f):return True
            unlock(f)
        path.unlink(missing_ok=True)
        return False
    except FileNotFoundError:return False
    except PermissionError:return True


def enqueue(root,job,cmd,env,cwd):
    root.mkdir(parents=True,exist_ok=True)
    mutex=root/'queue.lock'
    rc=125
    with guard(mutex):
        counter=root/'sequence'
        current=max([0,*[int(p.stem.split('_')[0]) for p in root.glob('[0-9]*_*.ticket')]])
        if counter.is_file():
            n=counter.read_text(encoding='ascii').strip()
            if n.isdigit():current=max(current,int(n))
        index=current+1
        counter.write_text(str(index),encoding='ascii')
        key=f'{index:014d}_{uuid.uuid4().hex}'
        path=root/(key+'.ticket')
        lease=open(path,'x+b',buffering=0)
        lease.write(b'1')
        if not try_lock(lease):
            lease.close()
            raise RuntimeError('Could not hold the newly allocated ticket')
        event(root,key,job,'queued')
    try:
        while True:
            with guard(mutex):
                before=sorted(p for p in root.glob('*.ticket') if p.name<path.name)
                if not any(is_live(p) for p in before):
                    event(root,key,job,'start')
                    break
            time.sleep(.42)
        env['REELS_IN_GATE']=str(root)
        if cmd[0].lower() in ('python','python.exe','python3'):cmd[0]=sys.executable
        with subprocess.Popen(cmd,cwd=cwd,env=env) as proc:
            try:rc=proc.wait()
            except BaseException:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait()
                raise
        return rc
    finally:
        with guard(mutex):
            unlock(lease)
            lease.close()
            path.unlink(missing_ok=True)
            event(root,key,job,'end',rc)


def environment(job,cwd):
    env=os.environ.copy()
    tmp=cwd/'tmp'
    tmp.mkdir(exist_ok=True)
    env.update(TMP=str(tmp),TEMP=str(tmp),TMPDIR=str(tmp),PYTHONUTF8='1',
               PYTHONDONTWRITEBYTECODE='1',REELS_JOB=str(cwd/'job.json'))
    dirs=[str(Path(__file__).resolve().parent)]
    if job.get('lib'):dirs.append(job['lib'])
    if env.get('PYTHONPATH'):dirs.append(env['PYTHONPATH'])
    env['PYTHONPATH']=os.pathsep.join(dirs)
    for k in ['OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','NUMEXPR_NUM_THREADS','OPENCV_FOR_THREADS_NUM']:env[k]='1'
    return env


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--job',type=Path,default=Path('job.json'))
    ap.add_argument('--root',type=Path,help='Shared lock directory when running outside a job')
    ap.add_argument('--light',action='store_true',help='Only for small extractions, preflight, single frames and unit tests')
    ap.add_argument('cmd',nargs=argparse.REMAINDER)
    a=ap.parse_args()
    cmd=a.cmd[1:] if a.cmd[:1]==['--'] else a.cmd
    if not cmd:ap.error('Pass a command after --')
    if a.job.is_file():
        job=json.loads(a.job.read_text(encoding='utf-8-sig'))
        cwd=a.job.resolve().parent
        root=Path(job['gate']).resolve()
    elif a.root:
        job={};cwd=Path.cwd();root=a.root.resolve()
    else:ap.error('Run in the assigned job folder or supply --job PATH')
    env=environment(job,cwd)
    if a.light:
        if cmd[0].lower() in ('python','python.exe','python3'):cmd[0]=sys.executable
        return subprocess.call(cmd,cwd=cwd,env=env)
    if env.get('REELS_IN_GATE'):ap.error('Already inside gate.py. Run the inner command directly.')
    return enqueue(root,job.get('id',cwd.name),cmd,env,cwd)


if __name__=='__main__':sys.exit(main())
