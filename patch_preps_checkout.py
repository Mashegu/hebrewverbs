#!/usr/bin/env python3
"""Safely attach the independent preps checkout to the existing registration module."""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import shutil
import tempfile

MARKER = "# HEBREWVERBS_PREPS_PAYMENT_V1"
INSERT = ('    ' + MARKER + '\n'
          '    from preps_checkout import install as install_preps_checkout\n'
          '    install_preps_checkout(app, accounts, globals())\n')


def patch(source):
    tree = ast.parse(source)
    functions = {n.name:n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
    for name in ("install","account_row","settings","checkout_url","matches_charge"):
        if name not in functions:
            raise ValueError("Unsupported checkout module: " + name)
    node = functions["install"]
    if [n.arg for n in node.args.args] != ["app","accounts","access_price"]:
        raise ValueError("Unexpected install() signature")
    if MARKER in source:
        if source.count(INSERT) != 1:
            raise ValueError("Incomplete preps checkout patch")
        return source
    if "install_preps_checkout" in source:
        raise ValueError("Unexpected existing preps installation")
    lines = source.splitlines(keepends=True)
    if node.lineno != node.body[0].lineno-1 or node.body[0].col_offset != 4:
        raise ValueError("Unexpected install() layout")
    lines.insert(node.body[0].lineno-1, INSERT)
    result = "".join(lines)
    compile(result,"<patched allpay_checkout.py>","exec")
    return result


def atomic(path, data, original=None):
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".preps-checkout-")
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if original is not None:
            os.chmod(tmp, original.st_mode & 0o777)
            if os.geteuid()==0:
                os.chown(tmp,original.st_uid,original.st_gid)
        else:
            os.chmod(tmp,0o644)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--file",required=True,help="Verified active allpay_checkout.py")
    ap.add_argument("--apply",action="store_true")
    args=ap.parse_args()
    path=Path(args.file)
    if path.is_symlink() or not path.is_file() or path.name!="allpay_checkout.py":
        raise SystemExit("STOP: select the verified active allpay_checkout.py")
    target=path.with_name("preps_checkout.py")
    helper=Path(__file__).resolve().with_name("preps_checkout.py").read_bytes()
    compile(helper,str(target),"exec")
    original=path.read_bytes()
    changed=patch(original.decode("utf-8")).encode("utf-8")
    if target.is_symlink() or target.exists() and target.read_bytes()!=helper:
        raise SystemExit("STOP: different preps_checkout.py already exists")
    if changed==original and target.exists():
        print("ALREADY INSTALLED");return
    print("Current SHA256:",hashlib.sha256(original).hexdigest())
    print("CHECK OK: isolated preps routes; existing checkout preserved")
    if not args.apply:
        print("DRY RUN: no files changed");return
    if path.read_bytes()!=original:
        raise SystemExit("STOP: source changed")
    backup=path.with_name(path.name+".before-preps-"+datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")+".bak")
    shutil.copy2(path,backup)
    if backup.read_bytes()!=original:
        raise SystemExit("STOP: backup verification failed")
    created=False
    try:
        if not target.exists():
            atomic(target,helper)
            created=True
        if path.read_bytes()!=original:
            raise RuntimeError("Source changed during installation")
        atomic(path,changed,path.stat())
    except BaseException:
        if created:target.unlink(missing_ok=True)
        raise
    print("BACKUP:",backup)
    print("PATCH APPLIED:",path)
    print("Restart ONLY the verified registration service, then check session and price routes.")


if __name__=="__main__":main()
