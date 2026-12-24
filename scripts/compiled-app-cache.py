#!/usr/bin/env python3
"""compiled-app-cache.py - reuse the .app of an app dir when nothing that goes into its compile changed.

    compiled-app-cache.py names    --bc-version V        (reads APP_DIRS and the other inputs that make up a kind of job)
    compiled-app-cache.py get      --cache DIR --app-dir project/D --dir-name D --symbols symbols --build build
                                   --tool-dir DIR --out build/X.app [--no-reuse] [-- COMPILE COMMAND...]
    compiled-app-cache.py put      --cache DIR --dir-name D --out build/X.app
    compiled-app-cache.py save-key --cache DIR [--prefix P --matched KEY]
    compiled-app-cache.py receive  --cache DIR
    compiled-app-cache.py report   --cache DIR

Used by the compile step of bc-test-from-source.yml (input compiled_app_cache). DIR holds KEY-CONTENT.app files (CONTENT is the
hash of the file, so a truncated entry is a miss) and state.json, which describes this run only. `get` prints "hit" (the .app is
at --out), "miss" (compile it, then call `put`) or "skip" (compile it, do not store it). Any error ends with a non-zero exit:
the workflow then turns the cache off for the rest of the job.

THE KEY is a hash of the content of everything the compiler reads:
  * every file of the app dir, with its path (app.json after the workflow patched it),
  * the compiler: every file of the tool folder (with a compiler that needs `dotnet`, also the installed runtimes),
  * every symbol package the workflow staged, and every .app committed in the app dir's .alpackages,
  * the whole compile command, the content of the folders of /assemblyprobingpaths, and this script,
  * the keys of the apps of this run it depends on. The key, not the file: two compiles of the same input differ in their build
    timestamp. Dependencies are followed through the apps of this run AND through the manifests of the packages, and `application`
    counts as a dependency. When that graph has a hole (a package that cannot be read, an id nothing knows), and when packages of
    a third party are in play (extra symbols, a committed .alpackages), the keys of all apps compiled before count.
An app with an input this script cannot follow (a symbolic link, a path that leaves the app dir, a missing or empty folder) is
never stored, and neither is an app that depends on one. In doubt the app is compiled.

--no-reuse computes the key but always answers "skip": for an app compiled with analyzers, whose diagnostics are the point.
names prints "prefix=" (this kind of job and BC version) and "any=" (this BC version): the caller restores by the first, then by
the second. save-key deletes the entries this run did not use and prints the key of what is left. It prints nothing when the run
added no entry, unless the restored cache (--matched) belongs to another kind of job.
receive is for a DIR that an earlier job of the run filled (input compiled_apps_artifact): it keeps the entries, deletes anything
else (a state.json holds hashes of the other machine) and prints how many entries there are. report prints one line: how many apps
of this run were reused, and which were compiled.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

import _bcapp

PROBING = '/assemblyprobingpaths:'
APPLICATION_APP_ID = 'c1335042-3002-4257-bf8a-75c898ccb1b8'
# The job inputs that decide which apps a job compiles and against what. Jobs that differ here keep separate caches.
JOB_INPUTS = ('APP_DIRS', 'TEST_APP_DIRS', 'BC_COUNTRY', 'PREPROCESSOR_SYMBOLS', 'ASSEMBLY_PROBING_PATHS',
              'EXTRA_SYMBOLS_ARTIFACT_NAME')
# The properties of AL that name a file, up to their ";". Other text with "../" (a URL in a test) is no input of the compile.
FILE_PROPERTY = re.compile(r'\b(?:RDLCLayout|WordLayout|ExcelLayout|LayoutFile|Scripts|StartupScript|RecreateScript|RefreshScript'
                           r'|StyleSheets|Images)\s*=([^;]*);', re.IGNORECASE)
# In such a value: a ".." segment, or an absolute path.
LEAVES_THE_DIR = re.compile(r"""\.\.[/\\]|[/\\]\.\.|'([/\\]|[A-Za-z]:)""")


class CannotFollow(Exception):
    """An input of the compile that is outside what the key covers."""


def file_hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:  # not hashlib.file_digest: that needs Python 3.11
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def tree_hash(root, skip=()):
    """The files below root: relative path and content. `skip`: names of folders to leave out."""
    h = hashlib.sha256()
    for d, dirs, files in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in skip)
        for name in dirs + files:
            if os.path.islink(os.path.join(d, name)):
                raise CannotFollow('symbolic link %s' % os.path.join(d, name))
        for name in sorted(files):
            full = os.path.join(d, name)
            h.update(('%s\0%s\n' % (os.path.relpath(full, root).replace(os.sep, '/'), file_hash(full))).encode())
    return h.hexdigest()


def tool_hash(root):
    """The compiler folder. A link in it (a .NET tool store has them) counts with the content it points to."""
    h = hashlib.sha256()
    for d, dirs, files in os.walk(root, followlinks=True):
        dirs.sort()
        for name in sorted(files):
            full = os.path.join(d, name)
            h.update(('%s\0%s\n' % (os.path.relpath(full, root), file_hash(full))).encode())
    return h.hexdigest()


def compiler_hash(tool_dir):
    if not os.path.isdir(tool_dir) or not os.listdir(tool_dir):
        raise CannotFollow('the compiler folder %s is missing or empty' % tool_dir)
    h = tool_hash(tool_dir)
    if not os.path.exists(os.path.join(tool_dir, 'alc')):  # alc.dll: the installed .NET runtime is part of the compiler
        h += subprocess.run(['dotnet', '--list-runtimes'], capture_output=True, text=True).stdout if shutil.which('dotnet') else ''
    return h


def folder_hash(folder, hasher):
    if not os.path.isdir(folder) or not os.listdir(folder):
        raise CannotFollow('the folder %s is missing or empty' % folder)
    return hasher(folder)


def outside_the_app_dir(app_dir, manifest):
    """Why an input of this app may lie outside its folder, or None."""
    values = [manifest]
    while values:
        v = values.pop()
        if isinstance(v, str) and '..' in re.split(r'[/\\]', v):
            return 'app.json has a ".." path'
        values.extend(v.values() if isinstance(v, dict) else v if isinstance(v, list) else [])
    for d, _dirs, files in os.walk(app_dir):
        for name in files:
            if name.lower().endswith('.al'):
                with open(os.path.join(d, name), 'rb') as f:
                    data = f.read()
                encoding = 'utf-16' if data[:2] in (b'\xff\xfe', b'\xfe\xff') else 'utf-8-sig'
                text = data.decode(encoding, errors='replace')
                if any(LEAVES_THE_DIR.search(value) for value in FILE_PROPERTY.findall(text)):
                    return '%s names a path outside the app dir' % name
    return None


def package_info(path):
    """[id, dependency ids] of a symbol package, or None when the manifest cannot be read."""
    info = _bcapp.read_app_info(path)
    if not info or not info.get('id') or 'application' not in info:
        return None
    deps = [d['id'] for d in info['dependencies']] + ([APPLICATION_APP_ID] if info['application'] else [])
    return [info['id'], deps]


def apps_in(folder):
    if not os.path.isdir(folder):
        return []
    return sorted(f for f in os.listdir(folder) if f.lower().endswith('.app'))


class State:
    def __init__(self, cache):
        self.path = os.path.join(cache, 'state.json')
        os.makedirs(cache, exist_ok=True)
        self.d = {'fixed': {}, 'apps': [], 'added': False}

    def load(self):
        if os.path.exists(self.path):
            with open(self.path, encoding='utf-8') as f:
                self.d = json.load(f)
        return self

    def save(self):
        with open(self.path, 'w', encoding='utf-8') as f:
            json.dump(self.d, f, indent=1)

    def fixed(self, name, compute):
        """A hash that is the same for every app of the run: computed once."""
        if name not in self.d['fixed']:
            self.d['fixed'][name] = compute()
        return self.d['fixed'][name]

    def app(self, dir_name):
        return next((a for a in self.d['apps'] if a['dir'] == dir_name), None)


def dependencies(app, state, packages, all_before):
    """The apps of this run that go into the compile of `app`: [(id, dir, key)], each key None when it cannot be known.
    `packages`: package_info of every package the compiler can see."""
    by_id, edges, ids = {}, {}, set()
    for a in state.d['apps']:
        by_id.setdefault(a['id'], []).append(a)
        edges.setdefault(a['id'], []).extend(a['deps'])
    for p in packages:
        if p is None:
            all_before = True
        else:
            edges.setdefault(p[0], []).extend(p[1])
    found = []
    if not all_before:
        found, todo, seen = [], list(app['deps']), set()
        while todo:
            i = todo.pop()
            if i in seen:
                continue
            seen.add(i)
            found.extend(by_id.get(i, []))
            all_before = all_before or i not in edges
            todo.extend(edges.get(i, []))
    if all_before:
        found = state.d['apps']
    return sorted(((a['id'], a['dir'], a['key']) for a in found), key=str)


def key_of(args, state):
    """(key, app record). Raises CannotFollow for an app that must not be stored."""
    with open(os.path.join(args.app_dir, 'app.json'), encoding='utf-8-sig') as f:
        text = f.read()
    manifest = json.loads(text)
    deps = [str(d.get('id') or d.get('appId') or '').lower() for d in manifest.get('dependencies') or []]
    if manifest.get('application'):
        deps.append(APPLICATION_APP_ID)
    record = {'dir': args.dir_name, 'id': str(manifest.get('id', '')).lower(), 'key': None, 'deps': deps,
              'out': os.path.basename(args.out)}
    old = state.app(args.dir_name)
    if old:
        state.d['apps'].remove(old)
    why = outside_the_app_dir(args.app_dir, manifest)
    if why:
        return record, why
    try:
        # .alpackages: the packages committed there or written by a script. The compile loop copies the apps of build/ into it before
        # this call; those this run compiled or reused count with their key, so only their names are left out.
        built = {a['out'] for a in state.d['apps']}
        folder = os.path.join(args.app_dir, '.alpackages')
        paths = sorted(os.path.join(d, n) for d, _dirs, files in os.walk(folder, followlinks=True) for n in files
                       if n.lower().endswith('.app') and not (d == folder and n in built))
        committed = [(os.path.relpath(p, folder), file_hash(p)) for p in paths]
        symbols = state.fixed('symbols', lambda: folder_hash(args.symbols, tree_hash))
        staged = state.fixed('packages', lambda: [package_info(os.path.join(args.symbols, n)) for n in apps_in(args.symbols)])
        extra = bool(committed) or bool(os.environ.get('EXTRA_SYMBOLS_ARTIFACT_NAME'))
        deps = dependencies(record, state, staged + [package_info(p) for p in paths], extra)
        unknown = [d for _i, d, k in deps if k is None]
        if unknown:
            return record, 'it depends on %s, which has no key' % unknown[0]
        probing = [p for f in args.flags if f.startswith(PROBING) for p in f[len(PROBING):].split(';')]
        wrapper = shutil.which(args.flags[0])  # `AL` is a script install-al-compiler.sh writes; it can add arguments of its own
        if not wrapper:
            raise CannotFollow('the compile command %s is not on PATH' % args.flags[0])
        inputs = {
            'script': [file_hash(__file__), file_hash(_bcapp.__file__)],
            'dir': args.dir_name,
            'files': tree_hash(args.app_dir, skip=('.alpackages', '.git')),
            'tool': state.fixed('tool', lambda: compiler_hash(args.tool_dir)),
            'symbols': symbols,
            'committed': committed,
            'command': args.flags,
            'wrapper': state.fixed('wrapper', lambda: file_hash(wrapper)),
            'probing': [state.fixed('probing ' + p, lambda p=p: folder_hash(p, tool_hash)) for p in probing],
            'dependencies': deps,
        }
    except CannotFollow as e:
        return record, str(e)
    record['key'] = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return record, None


def entries(cache, key):
    return [f for f in os.listdir(cache) if f.startswith(key + '-') and f.endswith('.app')]


def names(args):
    job = hashlib.sha256('\0'.join(os.environ.get(n, '') for n in JOB_INPUTS).encode()).hexdigest()[:12]
    every = 'compiled-apps-v1-%s-' % args.bc_version
    print('prefix=%sjob%s-\nany=%s' % (every, job, every))


def get(args):
    state = State(args.cache).load()
    record, why = key_of(args, state)
    state.d['apps'].append(record)
    answer = 'skip'
    if why:
        print('compiled app cache: %s is not stored: %s' % (args.dir_name, why), file=sys.stderr)
    elif not args.no_reuse:
        answer = 'miss'
        for name in entries(args.cache, record['key']):
            entry = os.path.join(args.cache, name)
            if name != '%s-%s.app' % (record['key'], file_hash(entry)):
                print('compiled app cache: %s is damaged, removed' % name, file=sys.stderr)
                os.remove(entry)
                continue
            os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
            shutil.copyfile(entry, args.out)
            record['used'] = record['reused'] = True
            answer = 'hit'
    state.save()
    print(answer)


def put(args):
    state = State(args.cache).load()
    record = state.app(args.dir_name)
    if not record or not record['key']:
        raise SystemExit('put without a key for %s' % args.dir_name)
    tmp = os.path.join(args.cache, record['key'] + '.tmp')
    shutil.copyfile(args.out, tmp)
    for name in entries(args.cache, record['key']):
        os.remove(os.path.join(args.cache, name))
    os.replace(tmp, os.path.join(args.cache, '%s-%s.app' % (record['key'], file_hash(tmp))))
    record['used'] = state.d['added'] = True
    state.save()


def save_key(args):
    state = State(args.cache).load()
    other_job = bool(args.prefix) and not args.matched.startswith(args.prefix)
    used = sorted(a['key'] for a in state.d['apps'] if a.get('used'))
    if not used or not (state.d['added'] or other_job):
        return
    for f in os.listdir(args.cache):
        if f != 'state.json' and not (f.endswith('.app') and f.split('-')[0] in used):
            os.remove(os.path.join(args.cache, f))
    os.remove(state.path)
    print(hashlib.sha256('\n'.join(used).encode()).hexdigest()[:32])


def receive(args):
    count = 0
    for name in os.listdir(args.cache):
        if re.fullmatch(r'[0-9a-f]{64}-[0-9a-f]{64}\.app', name):
            count += 1
        else:
            path = os.path.join(args.cache, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
    print(count)


def report(args):
    apps = State(args.cache).load().d['apps']
    used = {a['key'] for a in apps if a.get('used')}
    for name in os.listdir(args.cache):  # restored entries that this job did not take are not passed on
        if name.endswith('.app') and name.split('-')[0] not in used:
            os.remove(os.path.join(args.cache, name))
    compiled = [a['dir'] for a in apps if not a.get('reused')]
    print('compiled apps: %d reused, %d compiled%s' % (len(apps) - len(compiled), len(compiled),
                                                       ' (%s)' % ', '.join(compiled) if compiled else ''))
    if args.artifact and compiled and len(compiled) == len(apps):
        print('::warning::compiled apps: no app of artifact %s fits this job; it compiled every app' % args.artifact)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    flags = []
    if '--' in argv:
        i = argv.index('--')
        argv, flags = argv[:i], argv[i + 1:]
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('names').add_argument('--bc-version', required=True)
    g = sub.add_parser('get')
    for name in ('--cache', '--app-dir', '--dir-name', '--symbols', '--tool-dir', '--out'):
        g.add_argument(name, required=True)
    g.add_argument('--no-reuse', action='store_true')
    q = sub.add_parser('put')
    for name in ('--cache', '--dir-name', '--out'):
        q.add_argument(name, required=True)
    k = sub.add_parser('save-key')
    k.add_argument('--cache', required=True)
    k.add_argument('--prefix', default='')
    k.add_argument('--matched', default='')
    for name in ('receive', 'report'):
        sub.add_parser(name).add_argument('--cache', required=True)
    sub.choices['report'].add_argument('--artifact', default='')
    args = p.parse_args(argv)
    args.flags = flags
    {'names': names, 'get': get, 'put': put, 'save-key': save_key, 'receive': receive, 'report': report}[args.command](args)


if __name__ == '__main__':
    main()
