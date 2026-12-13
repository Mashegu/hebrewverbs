"""Install the two reviewed tables beside the selected HebrewVerbs API module."""
import argparse
import ast
from datetime import datetime
from pathlib import Path
import shutil
import tempfile
import os

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('api_module', type=Path, help='Path to the running API Python module')
target = parser.parse_args().api_module.resolve(strict=True)
release = Path(__file__).resolve().parent
original = target.read_bytes()
ast.parse(original, filename=str(target))
newline = b'\r\n' if b'\r\n' in original else b'\n'
entry = b'async def generate(req: GenerateRequest, request: Request):' + newline
hook = newline.join([
    b'    from printing_conjugations import find_printing_conjugation',
    b'    reviewed = find_printing_conjugation(req)',
    b'    if reviewed is not None:',
    b'        return validate_result(reviewed, req.section)',
    b'',
])
existing_import = b'from printing_conjugations import find_printing_conjugation'
if original.count(entry) != 1 or b'def validate_result(' not in original:
    raise SystemExit('API entry point differs. No files changed.')
if existing_import in original and b'    reviewed = find_printing_conjugation(req)' not in original:
    raise SystemExit('A different lookup is installed. No files changed.')
updated = original if b'    reviewed = find_printing_conjugation(req)' in original else original.replace(entry, entry + hook, 1)
compile(updated, str(target), 'exec')

companions = []
for filename in ('printing_conjugations.py', 'printing_conjugations.json'):
    source = release / filename
    destination = target.with_name(filename)
    if destination.exists() and destination.read_bytes() != source.read_bytes():
        raise SystemExit(f'{destination} already exists with different contents. No files changed.')
    companions.append((source, destination))

if updated != original:
    backup = target.with_name(target.name + datetime.now().strftime('.bak-%Y%m%d-%H%M%S-%f'))
    shutil.copy2(target, backup)
for source, destination in companions:
    if not destination.exists():
        shutil.copy2(source, destination)

if updated != original:
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as f:
        f.write(updated)
    staged = Path(f.name)
    try:
        shutil.copystat(target, staged)
        if os.geteuid() == 0:
            os.chown(staged, target.stat().st_uid, target.stat().st_gid)
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    print(f'Installed: {target}\nBackup: {backup}')
else:
    print(f'Already installed: {target}')
print('Restart the service that runs this module.')
