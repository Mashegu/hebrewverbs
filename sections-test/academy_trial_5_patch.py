import hashlib
import sys
from pathlib import Path

EXPECTED = "268a9417e39e5240be6b0834284d68aee36001084934de0915744bb23e658968"

def patch(source):
    pairs = [(b"TRIAL_ADDITIONS = 10", b"TRIAL_ADDITIONS = 5"),
             (b"'additions': TRIAL_ADDITIONS - usage[0]", b"'additions': max(0, TRIAL_ADDITIONS - usage[0])")]
    for old, new in pairs:
        if source.count(old) != 1:
            raise ValueError("Unexpected source: " + repr(old))
        source = source.replace(old, new, 1)
    compile(source, "academy_test_storage.py", "exec")
    return source

if __name__ == "__main__":
    src, dst = map(Path, sys.argv[1:])
    data = src.read_bytes()
    if hashlib.sha256(data).hexdigest() != EXPECTED:
        raise SystemExit("SOURCE HASH MISMATCH: no changes made")
    if src.resolve() == dst.resolve():
        raise SystemExit("Use a separate output file")
    dst.write_bytes(patch(data))
    print("TRIAL 5 PATCH OK")
