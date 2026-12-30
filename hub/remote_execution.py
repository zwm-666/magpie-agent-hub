"""Supervise only Hub-owned Linux process groups inside WSL and Docker."""
import json
import re
import subprocess

from .settings import HubError


# Static code, never interpolated with user text. Arguments carry JSON argv and a random job ID.
RUNNER = r'''
import json,os,signal,stat,subprocess,sys,tempfile,time
argv=json.loads(sys.argv[1]); token=sys.argv[2]
if len(token)!=32 or any(c not in "0123456789abcdef" for c in token): raise SystemExit(2)
base=os.path.join(tempfile.gettempdir(),"magpie-agent-hub-"+str(os.getuid()))
try: os.mkdir(base,0o700)
except FileExistsError: pass
info=os.lstat(base)
if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077: raise SystemExit(2)
record=os.path.join(base,token+".json"); cancel=os.path.join(base,token+".cancel"); done=os.path.join(base,token+".done")
child=None
image_dir=None
def stop(*unused):
    if child is not None and child.returncode is None:
        try: os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError: pass
signal.signal(signal.SIGTERM,stop); signal.signal(signal.SIGINT,stop); signal.signal(signal.SIGHUP,stop)
try:
    attached=sys.argv[3:]==["images"]
    limit=10485760 if attached else 1048576
    prompt=sys.stdin.buffer.read(limit+1)
    if len(prompt)>limit or os.path.exists(cancel): raise SystemExit(130)
    if attached:
        import base64
        text,images=json.loads(prompt)
        prompt=text.encode('utf-8')
        image_dir=tempfile.TemporaryDirectory(dir=base)
        for index,(suffix,data) in enumerate(images):
            if suffix not in ('.jpg','.jpeg','.webp','.png'): raise SystemExit(2)
            path=os.path.join(image_dir.name,str(index)+suffix)
            with open(path,'xb') as stream: stream.write(base64.b64decode(data,validate=True))
            argv.append('--image='+path)
    env=dict(os.environ); env["PATH"]=os.path.dirname(argv[0])+os.pathsep+env.get("PATH","")
    child=subprocess.Popen(argv,stdin=subprocess.PIPE,start_new_session=True,env=env)
    birth=open("/proc/%d/stat"%child.pid).read().rsplit(")",1)[1].split()[19]
    fd=os.open(record+".tmp",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w") as f: json.dump({"pid":child.pid,"birth":birth},f)
    os.replace(record+".tmp",record)
    if os.path.exists(cancel): stop()
    try:
        child.stdin.write(prompt); child.stdin.close()
        outcome=os.waitid(os.P_PID,child.pid,os.WEXITED|os.WNOWAIT)
    except (BrokenPipeError,KeyboardInterrupt):
        stop(); outcome=os.waitid(os.P_PID,child.pid,os.WEXITED|os.WNOWAIT)
    raise SystemExit(outcome.si_status if outcome.si_code==os.CLD_EXITED else 128+outcome.si_status)
finally:
    stop()
    confirmed=True
    if child is not None:
        try: child.wait(timeout=5)
        except subprocess.TimeoutExpired: confirmed=False
        deadline=time.monotonic()+2
        while confirmed:
            alive=False
            for entry in os.scandir("/proc"):
                if not entry.name.isdigit(): continue
                try:
                    fields=open(entry.path+"/stat").read(4096).rsplit(")",1)[1].split()
                    if int(fields[2])==child.pid and fields[0] not in ("Z","X"): alive=True; break
                except (OSError,ValueError,IndexError): pass
            if not alive: break
            if time.monotonic()>deadline: confirmed=False; break
            time.sleep(.03)
    if image_dir: image_dir.cleanup()
    fd=os.open(done+".tmp",os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"w") as f: json.dump({"confirmed":confirmed},f)
    os.replace(done+".tmp",done)
    for path in ((record,record+".tmp",cancel) if confirmed else ()):
        try: os.unlink(path)
        except FileNotFoundError: pass
'''

CANCEL = r'''
import json,os,signal,stat,sys,tempfile,time
token=sys.argv[1]
if len(token)!=32 or any(c not in "0123456789abcdef" for c in token): raise SystemExit(2)
base=os.path.join(tempfile.gettempdir(),"magpie-agent-hub-"+str(os.getuid()))
try: os.mkdir(base,0o700)
except FileExistsError: pass
info=os.lstat(base)
if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077: raise SystemExit(2)
marker=os.path.join(base,token+".cancel")
fd=os.open(marker,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600); os.close(fd)
deadline=time.monotonic()+7
while time.monotonic()<deadline:
    try:
        fd=os.open(os.path.join(base,token+".done"),os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd) as f: ack=json.load(f)
        if ack.get("confirmed"):
            print(json.dumps({"confirmed":True})); raise SystemExit(0)
        raise SystemExit(2)
    except FileNotFoundError: pass
    try:
        fd=os.open(os.path.join(base,token+".json"),os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd) as f: data=json.load(f)
        pid=int(data["pid"])
        birth=open("/proc/%d/stat"%pid).read().rsplit(")",1)[1].split()[19]
        if birth==str(data["birth"]) and os.getpgid(pid)==pid: os.killpg(pid,signal.SIGKILL)
    except (ProcessLookupError,FileNotFoundError): pass
    time.sleep(.05)
raise SystemExit(2)
'''

CLEANUP = r'''
import json,os,stat,sys,tempfile
token=sys.argv[1]
if len(token)!=32 or any(c not in "0123456789abcdef" for c in token): raise SystemExit(2)
base=os.path.join(tempfile.gettempdir(),"magpie-agent-hub-"+str(os.getuid()))
try: info=os.lstat(base)
except FileNotFoundError: raise SystemExit(0)
if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077: raise SystemExit(2)
try:
    fd=os.open(os.path.join(base,token+".done"),os.O_RDONLY|os.O_NOFOLLOW)
    with os.fdopen(fd) as f: ack=json.load(f)
    if not ack.get("confirmed"): raise SystemExit(2)
except FileNotFoundError:
    if any(os.path.lexists(os.path.join(base,token+s)) for s in (".json",".json.tmp",".cancel")): raise SystemExit(2)
for suffix in (".json",".json.tmp",".cancel",".done",".done.tmp"):
    try: os.unlink(os.path.join(base,token+suffix))
    except FileNotFoundError: pass
try: os.rmdir(base)
except OSError: pass
'''


def supervised(runtime, python, command, cwd, token, images=False):
    if not python or not re.fullmatch(r"[0-9a-f]{32}", token):
        raise HubError("remote_python_missing", "此环境需要 Python 3，才能保证远端取消不会遗留 Agent 进程")
    return runtime.wrap([python, "-c", RUNNER, json.dumps(command, ensure_ascii=True), token] + (["images"] if images else []),
                        interactive=True, cwd=cwd)


def probe_command(runtime, python, command):
    code = ("import json,os,sys; a=json.loads(sys.argv[1]); "
            "os.environ['PATH']=os.path.dirname(a[0])+os.pathsep+os.environ.get('PATH',''); "
            "os.execv(a[0],a)")
    return runtime.wrap([python, "-c", code, json.dumps(command, ensure_ascii=True)])


def cancel_remote(runtime, python, token):
    result = subprocess.run(runtime.wrap([python, "-c", CANCEL, token]), shell=False,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=12,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode or b'"confirmed": true' not in result.stdout:
        raise HubError("remote_cancel_unconfirmed", "运行环境未确认取消，请在原环境检查本次 Agent 进程；控制记录暂留以阻止延迟启动")
    return {"confirmed": True}


def cleanup_remote(runtime, python, token):
    result = subprocess.run(runtime.wrap([python, "-c", CLEANUP, token]), shell=False,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise HubError("remote_cleanup_failed", "未确认原环境任务已完全结束，临时控制记录保留；请在原环境核对")
