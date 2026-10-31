"""Every top-level module the backend imports must resolve in the given venv.

A fresh venv built from requirements.txt only has what the file pulls in; the
old venv had 353 packages, some of them imported directly without a pin. Run
with the venv under test:
  cd /var/www/goldventure/backend && venv-new/bin/python /root/import_coverage.py
Prints modules that do not resolve, with the files that import them.
"""
import ast
import os
import sys
import importlib.util
import collections

ROOT = '/var/www/goldventure/backend'
SKIP_DIRS = {'__pycache__', 'node_modules', '.git', 'chroma_db', 'media', 'staticfiles'}


def skip_dir(name):
    # Every venv: `venv`, `venv-new`, `venv-prev` and the dated `venv-<stamp>`
    # directories the symlinks point at since 2026-10-23. Walking one lists
    # every optional import of every installed package as 'unresolved'.
    return name in SKIP_DIRS or name.startswith('venv')
# Modules that only ever run on the GPU droplet, in the venv cloud-init builds
# from deploy/requirements-gpu.txt: their imports (docling) are not the main
# venv's business. 2026-10-31, when docling left requirements.txt.
SKIP_FILES = {'gpu_worker.py'}
LOCAL_TOP = set()
for entry in os.listdir(ROOT):
    p = os.path.join(ROOT, entry)
    if entry.endswith('.py'):
        LOCAL_TOP.add(entry[:-3])
    elif os.path.isdir(p) and not skip_dir(entry):
        LOCAL_TOP.add(entry)

imports = collections.defaultdict(set)
for dirpath, dirnames, filenames in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if not skip_dir(d)]
    for fn in filenames:
        if not fn.endswith('.py'):
            continue
        if dirpath == ROOT and fn in SKIP_FILES:
            continue
        path = os.path.join(dirpath, fn)
        try:
            tree = ast.parse(open(path, encoding='utf-8', errors='replace').read(), filename=path)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    imports[a.name.split('.')[0]].add(os.path.relpath(path, ROOT))
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imports[node.module.split('.')[0]].add(os.path.relpath(path, ROOT))

stdlib = set(sys.stdlib_module_names)
missing = {}
for mod, files in sorted(imports.items()):
    if mod in stdlib or mod in LOCAL_TOP or mod in ('__future__',):
        continue
    try:
        found = importlib.util.find_spec(mod) is not None
    except (ModuleNotFoundError, ValueError):
        found = False
    if not found:
        missing[mod] = sorted(files)

def is_test_file(rel_path: str) -> bool:
    """A test module, by Django's and pytest's conventions: tests.py,
    tests_*.py, test_*.py, or anything under a tests/ directory. A substring
    match would also excuse latest_*.py or contest/."""
    parts = rel_path.replace('\\', '/').split('/')
    name = parts[-1]
    return (name == 'tests.py' or name.startswith('tests_') or name.startswith('test_')
            or 'tests' in parts[:-1])


print(f"python {sys.version.split()[0]} at {sys.prefix}")
print(f"{len(imports)} distinct top-level imports; {len(missing)} unresolved")
for mod, files in missing.items():
    tests_only = all(is_test_file(f) for f in files)
    print(f"  {mod:28s} {'(tests only) ' if tests_only else ''}{', '.join(files[:4])}{' ...' if len(files) > 4 else ''}")
sys.exit(1 if any(not all(is_test_file(f) for f in fs) for fs in missing.values()) else 0)
