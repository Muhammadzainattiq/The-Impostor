#!/usr/bin/env node
/* npx the-impostor mcp gate.json
   npx the-impostor run npm start

   The Impostor is written in Python. This starts it for people who don't want to know that. The first time, it makes a
   small Python environment of its own in the cache folder, with two packages in it. Your project isn't touched.
   Everything it says about that goes to stderr, because in front of an agent's tools stdout is the line for MCP. */

import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = dirname(dirname(fileURLToPath(import.meta.url)));
const NEEDS = join(ROOT, 'requirements-command.txt');
const WINDOWS = process.platform === 'win32';
const START = 'import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); sys.argv[0] = "impostor"; runpy.run_module("impostor", run_name="__main__", alter_sys=True)';

/** What a command says, or nothing if it isn't there or doesn't work. */
const ask = (command, ...args) => { const { status, stdout } = spawnSync(command, args, { encoding: 'utf8' }); return status === 0 ? stdout.trim() : ''; };
const inside = home => join(home, ...(WINDOWS ? ['Scripts', 'python.exe'] : ['bin', 'python']));

function cache() {
  const base = process.env.XDG_CACHE_HOME || { win32: process.env.LOCALAPPDATA, darwin: join(homedir(), 'Library', 'Caches') }[process.platform] || join(homedir(), '.cache');
  return join(base, 'the-impostor', createHash('sha256').update(readFileSync(NEEDS)).digest('hex').slice(0, 12));
}

/** Python on Ubuntu and Debian comes without pip. Then this one file is taken from PyPI, and no other: its sum has to be right. */
const PIP = ['https://files.pythonhosted.org/packages/f3/6e/1736e5b4ae2b778ef2f81c47d797de9f891d4d8acb047a24ca37a60294dd/pip-26.2.1-py3-none-any.whl', '71138adf1f4ca900cdb7d289c21b7494329f2332b6d85f0e1c42108c0384ed3e'];
async function getPip(folder) {
  const answer = await fetch(PIP[0]), file = Buffer.from(await answer.arrayBuffer());
  if (createHash('sha256').update(file).digest('hex') !== PIP[1]) throw Error(`${PIP[0]} isn’t the file it should be.`);
  mkdirSync(folder, { recursive: true });
  writeFileSync(join(folder, 'pip.whl'), file);
  return join(folder, 'pip.whl', 'pip');
}

/** The commands that make the environment: with uv if it is there, which can also fetch Python, or else with Python itself. */
async function recipe(home) {
  if (ask('uv', '--version')) return [['uv', 'venv', '--quiet', '--no-project', '--python', '>=3.12', home], ['uv', 'pip', 'install', '--quiet', '--python', inside(home), '-r', NEEDS]];
  const can = 'import sys, importlib.util as u; print("" if sys.version_info < (3, 12) else "all" if u.find_spec("ensurepip") else "part")';
  const found = [['python3'], ['python'], ['py', '-3'], ['python3.14'], ['python3.13'], ['python3.12']].map(python => [python, ask(...python, '-c', can)]);
  const [python, has] = found.find(([, has]) => has === 'all') ?? found.find(([, has]) => has) ?? [];
  if (!python) throw Error('The Impostor needs Python 3.12 or newer, or uv, which brings its own: https://docs.astral.sh/uv/');
  const [how, pip] = has === 'all' ? [[], ['-m', 'pip']] : [['--without-pip'], [await getPip(`${home}.pip`)]];
  return [[...python, '-m', 'venv', ...how, home], [inside(home), ...pip, 'install', '--quiet', '--disable-pip-version-check', '-r', NEEDS]];
}

async function python() {
  if (process.env.IMPOSTOR_PYTHON) return process.env.IMPOSTOR_PYTHON;
  const home = cache();
  if (existsSync(inside(home))) return inside(home);
  const making = `${home}.${process.pid}`;  // two first starts at the same time don't get in each other's way
  mkdirSync(dirname(home), { recursive: true });
  console.error('Getting The Impostor ready. This happens only once…');
  try {
    for (const [command, ...args] of await recipe(making)) if (spawnSync(command, args, { stdio: ['ignore', 'ignore', 'inherit'] }).status !== 0) throw Error('That didn’t work. The lines above say why.');
    try { renameSync(making, home); } catch { /* another start at the same time was faster */ }
  } catch (error) {
    console.error(error.message);
    process.exitCode = 2;
  }
  for (const rest of [making, `${making}.pip`]) rmSync(rest, { recursive: true, force: true });
  return process.exitCode ? process.exit() : inside(home);
}

const child = spawn(await python(), ['-I', '-X', 'utf8', '-c', START, ROOT, ...process.argv.slice(2)], { stdio: 'inherit' });
process.on('SIGINT', () => {});  // Ctrl+C reaches the program by itself, and then the report still has to come
process.on('SIGTERM', () => child.kill('SIGTERM'));
child.on('error', error => { console.error(error.message); process.exitCode = 2; });
child.on('exit', (code, signal) => { process.exitCode = signal ? 1 : code; });
