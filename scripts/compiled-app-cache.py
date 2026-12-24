#!/usr/bin/env python3
"""compiled-app-cache.py - reuse the .app of an app dir when nothing that goes into its compile changed.

    compiled-app-cache.py get  --cache DIR --app-dir project/D --dir-name D --symbols symbols --build build
                               --tool-dir DIR --out build/X.app [--no-reuse] [-- FLAG...]
    compiled-app-cache.py put  --cache DIR --dir-name D --out build/X.app
    compiled-app-cache.py save-key --cache DIR

Used by the compile step of bc-test-from-source.yml (input compiled_app_cache). DIR holds KEY.app files and state.json, which
describes this run only. `get` prints "hit" (the .app is at --out), "miss" (compile it, then call `put`) or "skip" (compile it,
do not store it).

THE KEY is a hash of the content of everything the compiler reads:
  * every file of the app dir, with its path (app.json after the workflow patched it),
  * the compiler: every file of the tool folder,
  * every symbol package the workflow staged, and every .app committed in the app dir's .alpackages,
  * the compiler flags, and the content of the folders of /assemblyprobingpaths,
  * the keys of the apps of this run it depends on, directly or through another one. The key, not the file: two compiles of the same
    input differ in their build timestamp. When packages of a third party are in play (extra symbols, a committed .alpackages),
    they can depend on an app of this run without app.json saying so: then the keys of all apps compiled before count.
An app with an input this script cannot follow (a symbolic link, a ".." path in app.json) is never stored, and neither is an app
that depends on one. A key is never compared by name or date, so a cache of an older run can only miss, not be wrong.

--no-reuse computes the key but always answers "skip": for an app compiled with analyzers, whose diagnostics are the point.
save-key deletes the entries this run did not use and prints the key of what is left, or nothing when the run added no entry.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

VERSION = 'compiled-app-cache 1'
PROBING = '/assemblyprobingpaths:'


class CannotFollow(Exception):
    """An input of the compile that is outside what the key covers."""


def file_hash(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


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


def dependencies(app, state, all_before):
    """The apps of this run that go into the compile of `app`: [(id, key)], each key None when it cannot be known."""
    by_id = {}
    for a in state.d['apps']:
        by_id.setdefault(a['id'], []).append(a)
    if all_before:
        found = state.d['apps']
    else:
        found, todo, seen = [], list(app['deps']), set()
        while todo:
            i = todo.pop()
            if i in seen:
                continue
            seen.add(i)
            for a in by_id.get(i, []):
                found.append(a)
                todo.extend(a['deps'])
    return sorted(((a['id'], a['dir'], a['key']) for a in found), key=str)


def key_of(args, state):
    """(key, app record). Raises CannotFollow for an app that must not be stored."""
    with open(os.path.join(args.app_dir, 'app.json'), encoding='utf-8-sig') as f:
        text = f.read()
    manifest = json.loads(text)
    record = {'dir': args.dir_name, 'id': str(manifest.get('id', '')).lower(), 'key': None,
              'deps': [str(d.get('id') or d.get('appId') or '').lower() for d in manifest.get('dependencies') or []]}
    old = state.app(args.dir_name)
    if old:
        state.d['apps'].remove(old)
    if '..' in text:
        return record, 'app.json has a ".." path'
    try:
        # .alpackages: the packages committed there. The compile loop copies the apps of build/ into it before this call; they count
        # with their key.
        built = set(apps_in(args.build))
        packages = os.path.join(args.app_dir, '.alpackages')
        committed = [(n, file_hash(os.path.join(packages, n))) for n in apps_in(packages) if n not in built]
        extra = bool(committed) or bool(os.environ.get('EXTRA_SYMBOLS_ARTIFACT_NAME'))
        deps = dependencies(record, state, extra)
        unknown = [d for _i, d, k in deps if k is None]
        if unknown:
            return record, 'it depends on %s, which has no key' % unknown[0]
        probing = [p for f in args.flags if f.startswith(PROBING) for p in f[len(PROBING):].split(';')]
        inputs = {
            'version': VERSION,
            'dir': args.dir_name,
            'files': tree_hash(args.app_dir, skip=('.alpackages', '.git')),
            'tool': state.fixed('tool', lambda: tool_hash(args.tool_dir)),
            'symbols': state.fixed('symbols', lambda: tree_hash(args.symbols)),
            'committed': committed,
            'flags': args.flags,
            'probing': [state.fixed('probing ' + p, lambda p=p: tool_hash(p)) for p in probing],
            'dependencies': deps,
        }
    except CannotFollow as e:
        return record, str(e)
    record['key'] = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    return record, None


def get(args):
    state = State(args.cache).load()
    record, why = key_of(args, state)
    state.d['apps'].append(record)
    answer = 'skip'
    if why:
        print('compiled app cache: %s is not stored: %s' % (args.dir_name, why), file=sys.stderr)
    elif not args.no_reuse:
        entry = os.path.join(args.cache, record['key'] + '.app')
        answer = 'hit' if os.path.exists(entry) else 'miss'
        if answer == 'hit':
            os.makedirs(os.path.dirname(args.out) or '.', exist_ok=True)
            shutil.copyfile(entry, args.out)
            record['used'] = True
    state.save()
    print(answer)


def put(args):
    state = State(args.cache).load()
    record = state.app(args.dir_name)
    if not record or not record['key']:
        raise SystemExit('put without a key for %s' % args.dir_name)
    entry = os.path.join(args.cache, record['key'] + '.app')
    shutil.copyfile(args.out, entry + '.tmp')
    os.replace(entry + '.tmp', entry)
    record['used'] = state.d['added'] = True
    state.save()


def save_key(args):
    state = State(args.cache).load()
    if not state.d['added']:
        return
    used = sorted(a['key'] for a in state.d['apps'] if a.get('used'))
    for f in os.listdir(args.cache):
        if f != 'state.json' and f[:-len('.app')] not in used:
            os.remove(os.path.join(args.cache, f))
    os.remove(state.path)
    print(hashlib.sha256('\n'.join(used).encode()).hexdigest()[:32])


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    flags = []
    if '--' in argv:
        i = argv.index('--')
        argv, flags = argv[:i], argv[i + 1:]
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = p.add_subparsers(dest='command', required=True)
    g = sub.add_parser('get')
    for name in ('--cache', '--app-dir', '--dir-name', '--symbols', '--build', '--tool-dir', '--out'):
        g.add_argument(name, required=True)
    g.add_argument('--no-reuse', action='store_true')
    q = sub.add_parser('put')
    for name in ('--cache', '--dir-name', '--out'):
        q.add_argument(name, required=True)
    sub.add_parser('save-key').add_argument('--cache', required=True)
    args = p.parse_args(argv)
    args.flags = flags
    {'get': get, 'put': put, 'save-key': save_key}[args.command](args)


if __name__ == '__main__':
    main()
