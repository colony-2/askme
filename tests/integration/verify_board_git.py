"""Exercise pnpm Git preparation using an archived Ask tree and no npm on PATH."""

import base64
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import yaml


BOARD = Path('packages/practice-board')
NAME = '@askme/practice-board'
PNPM_VERSION = '10.0.0'
PNPM_INTEGRITY = ('uP71SUvT/ky9Ttq9B0XfLuW+PksLiwj6ZDqj5MZwLMwPANaPqKjJhYpzWgAySFpEmQ7SgQUmyHXkFvABsX3xKw==')
BOARD_DIST_FILES = {'index.js', 'index.d.ts', 'practice-board.mjs', 'style.css', 'style.d.css.ts'}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def capture(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def git_call(directory, *args):
    return capture('git', '-C', directory, *args, env={
        'PATH': os.environ['PATH'], 'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
        'GIT_AUTHOR_NAME': 'Ask Verify', 'GIT_AUTHOR_EMAIL': 'verify@example.invalid',
        'GIT_COMMITTER_NAME': 'Ask Verify', 'GIT_COMMITTER_EMAIL': 'verify@example.invalid',
    })


def commit_tree(directory):
    git_call(directory, 'add', '--all', '--force')
    tree = git_call(directory, 'write-tree')
    return tree, git_call(directory, 'commit-tree', tree, '-m', 'Ask Verify fixture')


def snapshot_source(source, scratch, expected_tree=None):
    source_board = source / BOARD
    assert not (source_board / 'dist').exists() and not (source_board / 'dist').is_symlink(), 'Tracked board dist'
    assert not (source_board / 'node_modules').exists(), 'Not a clean archive'
    fixture = scratch / 'ask-git-source'
    shutil.copytree(source, fixture, symlinks=True, ignore=shutil.ignore_patterns('.git'))
    git_call(fixture, 'init', '--quiet', '--template=')
    tree, revision = commit_tree(fixture)
    if expected_tree is not None:
        assert tree == expected_tree, (tree, expected_tree)
    git_call(fixture, 'update-ref', 'HEAD', revision)
    return fixture, tree, revision


def isolated_pnpm(scratch):
    tooling = scratch / 'ask-git-tooling'
    binaries = tooling / 'bin'
    binaries.mkdir(parents=True)
    subprocess.run(['npm', 'pack', '--quiet', '--ignore-scripts', '--registry=https://registry.npmjs.org',
                    '--pack-destination', tooling, f'pnpm@{PNPM_VERSION}'], check=True)
    tarball = tooling / f'pnpm-{PNPM_VERSION}.tgz'
    assert base64.b64encode(hashlib.sha512(tarball.read_bytes()).digest()).decode() == PNPM_INTEGRITY
    with tarfile.open(tarball) as packed:
        packed.extractall(tooling, filter='data')
    for executable in ('node', 'git', 'sh', 'sed', 'dirname', 'uname'):
        path = shutil.which(executable)
        assert path, f'Missing {executable}'
        (binaries / executable).symlink_to(Path(path).resolve())
    pnpm = binaries / 'pnpm'
    pnpm.write_text(f'''#!{binaries / 'node'}
const fs = require('node:fs');
const {{ createHash }} = require('node:crypto');
const {{ spawnSync }} = require('node:child_process');
const args = process.argv.slice(2);
const isBoard = process.cwd().endsWith('/{BOARD.as_posix()}');
const readLock = () => fs.existsSync('pnpm-lock.yaml')
  ? createHash('sha256').update(fs.readFileSync('pnpm-lock.yaml')).digest('hex') : null;
const before = isBoard ? readLock() : null;
const child = spawnSync(process.execPath, [{json.dumps(str(tooling / 'package/bin/pnpm.cjs'))}, ...args],
  {{stdio: 'inherit'}});
if (isBoard) fs.appendFileSync(process.env.ASK_PNPM_TRACE, JSON.stringify({{
  args, before, after: readLock(), npmOnPath: process.env.PATH.split(':')
    .some(path => fs.existsSync(require('node:path').join(path, 'npm'))), status: child.status
}}) + '\\n');
process.exit(child.status ?? 1);
''')
    pnpm.chmod(0o755)
    assert shutil.which('npm', path=str(binaries)) is None
    return binaries


def run_logged(directory, log, env, *args):
    result = subprocess.run(args, cwd=directory, env=env, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    with log.open('a') as stream:
        stream.write(f'\n$ {" ".join(map(str, args))}\nexit={result.returncode}\n{result.stdout}')
    return result


def prepare_consumer(directory, fixture, revision, host):
    directory.mkdir()
    for name in ('app.tsx', 'index.html', 'tsconfig.json'):
        shutil.copyfile(host / name, directory / name)
    manifest = json.loads((host / 'package.json').read_text())
    manifest['dependencies'][NAME] = f'git+{fixture.as_uri()}#{revision}&path:/{BOARD}'
    (directory / 'package.json').write_text(json.dumps(manifest) + '\n')


def check_resolution(lock, revision, fixture):
    parsed = yaml.safe_load(lock.read_text())
    dependency = parsed['importers']['.']['dependencies'][NAME]['version']
    key = f'{NAME}@{dependency.split("(", 1)[0]}'
    resolution = parsed['packages'][key]['resolution']
    assert resolution == {'type': 'git', 'repo': fixture.as_uri(), 'commit': revision, 'path': f'/{BOARD}'}, resolution
    return resolution


def check_exports(consumer, env, log, scripts):
    program = f'''
import {{existsSync, statSync}} from 'node:fs';
import {{fileURLToPath}} from 'node:url';
import {{strict as assert}} from 'node:assert';
for (const spec of [{json.dumps(NAME)}, {json.dumps(NAME + '/style.css')}]) {{
  const path = fileURLToPath(import.meta.resolve(spec));
  assert.equal(existsSync(path), {str(scripts).lower()}, spec);
  if (existsSync(path)) assert.ok(statSync(path).size > 0, spec);
}}
{f"assert.equal(typeof (await import({json.dumps(NAME)})).PracticeBoard, 'function');" if scripts else ''}
'''
    result = run_logged(consumer, log, env, 'node', '--input-type=module', '-e', program)
    assert result.returncode == 0, result.stdout


def verify_git_board(snapshot, scratch, evidence, reference, reference_revision=None):
    fixture, tree, revision = snapshot
    board_lock = fixture / BOARD / 'pnpm-lock.yaml'
    npm_lock = fixture / BOARD / 'package-lock.json'
    nested_hash = sha256(board_lock)
    npm_packages = json.loads(npm_lock.read_text())['packages']
    pnpm_packages = yaml.safe_load(board_lock.read_text())['packages']
    assert {f'{path.removeprefix("node_modules/")}@{entry["version"]}': entry['integrity']
            for path, entry in npm_packages.items() if path} == {
                package: entry['resolution']['integrity'] for package, entry in pnpm_packages.items()}
    bins = isolated_pnpm(scratch)
    host = fixture / 'tests/integration/practice-board-host'
    log = evidence / 'board-git-install.log'
    home = scratch / 'ask-git-home'
    home.mkdir()
    env = {'PATH': str(bins), 'HOME': str(home), 'LANG': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
           'GIT_CONFIG_GLOBAL': os.devnull, 'npm_config_registry': 'https://registry.npmjs.org',
           'npm_config_update_notifier': 'false'}
    assert capture('pnpm', '--version', env=env) == PNPM_VERSION
    receipt = {'node': capture('node', '--version', env=env), 'pnpm': PNPM_VERSION,
               'candidate': os.environ.get('CANDIDATE'), 'source_tree': tree, 'fixture': revision,
               'npm_reference': reference_revision, 'build_lock': nested_hash, 'cases': {}}
    assert {path.name for path in reference.iterdir()} == BOARD_DIST_FILES
    positive_lock = None
    for case, error in (('enabled', None), ('disabled', None), ('stale', 'ERR_PNPM_OUTDATED_LOCKFILE'),
                        ('missing', 'ERR_PNPM_NO_LOCKFILE')):
        variant = revision
        if error:
            original = board_lock.read_bytes()
            try:
                if case == 'missing':
                    board_lock.unlink()
                else:
                    board_lock.write_bytes(original.replace(b'specifier: 5.8.3', b'specifier: 5.8.2'))
                    assert board_lock.read_bytes() != original
                _, variant = commit_tree(fixture)
                git_call(fixture, 'update-ref', f'refs/heads/lock-{case}', variant)
            finally:
                board_lock.write_bytes(original)
        consumer = scratch / f'git-consumer-{case}'
        prepare_consumer(consumer, fixture, variant, host)
        lock = consumer / 'pnpm-lock.yaml'
        trace = scratch / f'git-trace-{case}.jsonl'
        case_home = consumer / '.home'
        case_home.mkdir()
        case_env = {**env, 'HOME': str(case_home), 'ASK_PNPM_TRACE': str(trace)}
        if case == 'disabled':
            lock.write_bytes(positive_lock)
            assert not (consumer / 'node_modules').exists()
        else:
            outcome = run_logged(consumer, log, case_env, 'pnpm', 'install', '--lockfile-only', '--ignore-scripts',
                                 '--store-dir', scratch / f'git-lock-store-{case}')
            assert outcome.returncode == 0, outcome.stdout
        resolution = check_resolution(lock, variant, fixture)
        before = lock.read_bytes()
        if case == 'enabled':
            positive_lock = before
        store = scratch / f'git-install-store-{case}'
        assert not store.exists() and not (consumer / 'node_modules').exists()
        flags = [] if error else ['--frozen-lockfile']
        if case == 'disabled':
            flags.append('--ignore-scripts')
        outcome = run_logged(consumer, log, case_env, 'pnpm', 'install', '--store-dir', store, *flags)
        assert lock.read_bytes() == before, f'{case} changed the consumer lock'
        calls = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
        assert not any(call['npmOnPath'] for call in calls), calls
        assert [call['args'] for call in calls] == (
            [] if case == 'disabled' else [['install']] if error else [['install'], ['run', 'build']]), (calls, outcome.stdout)
        if error:
            assert outcome.returncode != 0 and error in outcome.stdout and calls[0]['status'] != 0, outcome.stdout
            assert calls[0]['before'] == calls[0]['after'], calls
            assert (calls[0]['before'] is None) == (case == 'missing'), calls
        else:
            assert outcome.returncode == 0, outcome.stdout
            check_exports(consumer, case_env, log, scripts=case == 'enabled')
            dist = consumer / 'node_modules' / NAME / 'dist'
            if case == 'enabled':
                assert all(call['before'] == call['after'] == nested_hash and call['status'] == 0 for call in calls), calls
                assert {path.name for path in dist.iterdir()} == BOARD_DIST_FILES
                for name in sorted(BOARD_DIST_FILES):
                    path = dist / name
                    assert not path.is_symlink() and path.read_bytes() == (reference / name).read_bytes() and path.stat().st_size, name
                build = run_logged(consumer, log, case_env, 'pnpm', 'run', 'build')
                assert build.returncode == 0, build.stdout
                css = list((consumer / 'dist/assets').glob('*.css'))
                assert any('.decision-board' in path.read_text() for path in css), css
                receipt['dist'] = {name: sha256(dist / name) for name in sorted(BOARD_DIST_FILES)}
            else:
                assert not dist.exists(), 'Scripts-disabled consumer unexpectedly has dist'
        receipt['cases'][case] = dict(resolution=resolution, lock=sha256(lock), status=outcome.returncode,
                                      preparation=calls, expected_error=error)
        print(f'Cold pnpm Git install {case}: passed', flush=True)
    assert sha256(board_lock) == nested_hash
    (evidence / 'board-git-check.json').write_text(json.dumps(receipt, indent=2) + '\n')
