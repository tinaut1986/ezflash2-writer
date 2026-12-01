"""List every translatable string (tr('...') calls plus runtime-translated tables) and check a locale file.
Usage: i18n_keys.py [locale.json]   prints missing/unused keys when a locale file is given."""
import ast, json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parent.parent / 'ezflash2'
keys = []
for f in sorted(ROOT.glob('*.py')):
    tree = ast.parse(f.read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'tr' and node.args \
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            keys.append(node.args[0].value)
        if isinstance(node, ast.Assign) and any(getattr(t, 'id', '') == 'STATE_TEXT' for t in node.targets):
            for v in node.value.values:
                for el in v.elts[:2]:
                    if isinstance(el, ast.Constant) and el.value and not el.value.startswith('#'):
                        keys.append(el.value)
keys += ['ninguna', 'SRAM', 'FLASH1M', 'FLASH512', 'FLASH', 'EEPROM']   # save labels shown via tr(game.save)
keys = list(dict.fromkeys(keys))
if len(sys.argv) > 1:
    table = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding='utf-8'))
    missing = [k for k in keys if k not in table]
    unused = [k for k in table if k not in keys]
    bad = [k for k in keys if k in table and set(__import__('re').findall(r'{(\w+)}', k)) != set(__import__('re').findall(r'{(\w+)}', table[k]))]
    print(f'{len(keys)} keys, {len(missing)} missing, {len(unused)} unused, {len(bad)} placeholder mismatches')
    for k in missing: print('MISSING:', k)
    for k in unused: print('UNUSED:', k)
    for k in bad: print('PLACEHOLDERS:', k)
    sys.exit(1 if missing or bad else 0)
print(json.dumps(keys, ensure_ascii=False, indent=0))
