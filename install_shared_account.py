#!/usr/bin/env python3
"""Install only the verified shared-account files. Default: read-only check.
No database writes, no restart, no modification to learning pages or AI port.
Run from the same folder as the eight release files.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import urlopen

OLD = {'account.html': ['a126581abd593293b21bbee919a0892c8f496cd51523e201c79a16a0e407b134', '3cc48118bd482399a18807f1a0b04a74b47894f237f0668aca96396dffed0418'], 'user-progress.html': ['3db6d440b02e44e1d87c7085809e6a60bb5b06d8e58cc49fafcda26e8310a58c', 'b7ae782d4dcc44f5614b5b6ec76baabe72e99961d86aeed46ac3a6856178979f'], 'allpay_checkout.py': ['58ff35d3719f0036cd85922dfae7488af88b5159d16c1a541a229d1ba7383995'], 'user_progress_admin.py': ['064900d0991012282dcf236e2114ae268da6b5e7ebfebdad9f318684b54ba730'], 'index-verbs.html': ['15a01a9eca0df13fe7e13381d285f9af927ce3aa826d435d5b33b7559a1fab6c'], 'account-preps.html': ['27e026decf68c1bab41f8077ac7ffbf93836dae9873e34608b55efdbd1d748f9'], 'preps_checkout.py': ['b2958fc8d538d0b8d6f23bd97dd83e071e50acedbc7342a065b5adaa70e6cc2c'], 'index-preps.html': ['acc46c98d413917aa993aee55b91c95301315f6b3fc406d6dde4d408a35921e0']}
NEW = {'index-preps.html': '341135af656a1dc452bb07b4e2c18d01832ca184f5e34a80547d8e0fc6afe04b', 'index-verbs.html': 'df34a91998baf2d98b3d6aacfe205216ff2c8f5f63e1be651a665072511e3456', 'allpay_checkout.py': 'b7d3061ab7a731d2585ac5e4d41b547ca98e90d71a88e07fd9a3a67bc6ee8d5d', 'user_progress_admin.py': '6b04e6ceb76c4bb2dd02e968d109fdc286b441956b8788293bf02dc711208e69', 'account-preps.html': 'deda114f9f74b3e1109a013001c555e075ad8ff2c5febeecda4046d573deb82d', 'preps_checkout.py': 'fb809c0a7d651ae6020246793943dbd752bfc42c56ca4d264ce8e7f866dcb367', 'account.html': 'a74ffbc0ffcdd69ad7a75137785197d8ca0f1ccef9c13240c4916d54ef347e9f', 'user-progress.html': '2a8f64d93ed718b33f50c632a171c67cd3f439890b29b3f41ca0de061c3f5fb0'}

SERVICE_FILES = ('account.html','user-progress.html','allpay_checkout.py','user_progress_admin.py','preps_checkout.py')
STATIC_FILES = ('index-verbs.html','index-preps.html','account-preps.html')
NEW_ALLOWED = {'preps_checkout.py','index-verbs.html','index-preps.html','account-preps.html'}
HERE = Path(__file__).resolve().parent
WEB = Path('/var/www/hebrewverbs-clean')

def digest(data):
    return hashlib.sha256(data).hexdigest()

def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Not a regular file: '+str(path))
    return path.read_bytes()

def get_registration():
    listeners = subprocess.check_output(['ss','-H','-ltnp','sport','=',':8003'],text=True)
    pids = set(re.findall(r'pid=(\d+)',listeners))
    if len(pids)!=1:
        raise ValueError('Expected one registration listener on port 8003')
    pid = int(pids.pop())
    proc = Path('/proc')/str(pid)
    service = 'hebrewverbs-registration-mail-recovery.service'
    expected_pid = subprocess.check_output(['systemctl','show',service,'-p','MainPID','--value'],text=True).strip()
    if expected_pid != str(pid) or '/system.slice/'+service not in proc.joinpath('cgroup').read_text():
        raise ValueError('Port 8003 is not owned by the verified registration recovery service')
    reg = proc.joinpath('cwd').resolve(strict=True)
    if reg != Path('/opt/hebrewverbs-registration-test.gNlPFJ'):
        raise ValueError('Registration working directory changed; manual verification needed')
    if not reg.joinpath('registration.py').is_file():
        raise ValueError('Missing registration.py in process working directory')
    with urlopen('http://127.0.0.1:8003/registration-test/account/session',timeout=5) as response:
        if not isinstance(json.load(response),dict):
            raise ValueError('Registration session endpoint does not respond')
    with urlopen('http://127.0.0.1:8003/registration-test/?mode=login&view=account',timeout=5) as response:
        live_account=response.read()
    if digest(live_account) not in OLD['account.html']+[NEW['account.html']]:
        raise ValueError('The running account page differs from the verified repository version')
    return pid, reg

def plan(reg, web, proc_root=None):
    change=[]
    for dirpath, names in ((reg,SERVICE_FILES),(web,STATIC_FILES)):
        if not dirpath.is_dir():
            raise ValueError('Directory missing: '+str(dirpath))
        for name in names:
            src = read(HERE/name)
            if digest(src)!=NEW[name]:
                raise ValueError('Release file is different: '+name)
            if name.endswith('.py'):
                compile(src,str(dirpath/name),'exec')
            target=dirpath/name
            if target.is_symlink():
                raise ValueError('Symlink target: '+str(target))
            exists=target.exists()
            current=read(target) if exists else None
            if current is not None and digest(current) not in OLD[name]+[NEW[name]]:
                raise ValueError('Current file differs; manual review needed: '+str(target)+' SHA256 '+digest(current))
            if current is None and name not in NEW_ALLOWED:
                raise ValueError('Required current file missing: '+str(target))
            if proc_root is not None and dirpath==reg:
                active=proc_root/target.relative_to('/')
                if active.exists()!=exists or (exists and not os.path.samestat(active.stat(),target.stat())):
                    raise ValueError('Process sees a different file (possible bind mount): '+str(target))
            if current!=src:
                change.append((target,src,current))
    return change

def atomic(path,data,metadata=None):
    fd,tmp=tempfile.mkstemp(prefix='.shared-account-',dir=path.parent)
    tmp=Path(tmp)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        if metadata:
            shutil.copystat(metadata,tmp);st=metadata.stat()
            if os.geteuid()==0:os.chown(tmp,st.st_uid,st.st_gid)
        else:tmp.chmod(0o644)
        tmp.replace(path)
    finally:tmp.unlink(missing_ok=True)

def apply(change,backup_root):
    backup_root.mkdir(mode=0o700,parents=False,exist_ok=False)
    backup={}
    manifest=[]
    for n,(path,_,current) in enumerate(change):
        if current is not None:
            b=backup_root/(str(n)+'-'+path.name)
            shutil.copy2(path,b)
            if b.read_bytes()!=current:raise ValueError('Backup verification failed: '+str(path))
            backup[path]=b
        manifest.append({'target':str(path),'backup':str(backup[path]) if path in backup else None})
    (backup_root/'manifest.json').write_text(json.dumps(manifest,indent=2))
    written=[]
    try:
        for path,data,current in change:
            if (read(path) if path.exists() else None)!=current:
                raise ValueError('Current source changed during installation: '+str(path))
            atomic(path,data,backup.get(path));written.append(path)
        for path,data,_ in change:
            if read(path)!=data:raise ValueError('Final verification failed: '+str(path))
    except BaseException:
        for path in reversed(written):
            if path in backup:atomic(path,backup[path].read_bytes(),backup[path])
            else:path.unlink(missing_ok=True)
        raise

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--apply',action='store_true',help='Apply only after successful dry run')
    args=parser.parse_args()
    try:
        pid,reg=get_registration()
        print('Registration PID:',pid,'working directory:',reg)
        change=plan(reg,WEB,Path('/proc')/str(pid)/'root')
        for path,_,_ in change:print('READY:',path)
        print('CHECK OK: exact repository baselines, Python syntax, active mount, independent checkout, no AI changes')
        if not args.apply:
            print('DRY RUN: no files changed.');return
        if not change:
            print('ALREADY INSTALLED');return
        backup=Path('/root')/('shared-account-backup-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f'))
        apply(change,backup)
        print('BACKUP:',backup)
        print('FILES UPDATED. Restart only the verified registration service on port 8003, then test both sections.')
    except Exception as error:
        raise SystemExit('STOP: '+str(error))
if __name__=='__main__':main()
