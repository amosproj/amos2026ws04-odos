"""Validate RUML 1.0 documents against the official schema, not rule execution.
Install: python -m pip install ruml-schema==1.0.0 jsonschema
Run: python validate_ruml.py [file.ruml ...]
Or use --schema path/to/ruml.schema.json (official schema downloaded separately).
"""
import argparse
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--schema', type=Path)
p.add_argument('files', nargs='*', type=Path)
a = p.parse_args()
if a.schema:
    schema = json.loads(a.schema.read_text(encoding='utf-8'))
else:
    from ruml_schema import load_ruml_schema
    schema = load_ruml_schema()
assert schema['$id'] == 'https://ruml.org/1.0.0/schemas/ruml.schema.json', 'Expected official RUML 1.0.0 schema'
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema, format_checker=FormatChecker())
files = a.files or [Path(__file__).with_name(n) for n in ('mbo-setback-6-5.ruml', 'machinery-regulation-13-2.ruml')]
failed = False
for file in files:
    try:
        doc = json.loads(file.read_text(encoding='utf-8'))
        errors = sorted(validator.iter_errors(doc), key=lambda e: tuple(map(str, e.absolute_path)))
    except (OSError, ValueError) as exc:
        print(f'{file.name}: FAIL ({exc})')
        failed = True
        continue
    print(f'{file.name}: {"FAIL" if errors else "PASS"} ({len(errors)} schema errors)')
    for error in errors:
        path = '/' + '/'.join(str(x) for x in error.absolute_path)
        print(f'  {path}: {error.message}')
    failed |= bool(errors)
raise SystemExit(int(failed))
