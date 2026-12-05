import {spawnSync} from 'node:child_process';
import {resolve} from 'node:path';
import {root} from './env.mjs';
const result=spawnSync(resolve(root,'services/analyzer/.venv/bin/python'),[resolve(root,'scripts/provision.py'),...process.argv.slice(2)],{cwd:root,stdio:'inherit',env:{...process.env,PYTHONDONTWRITEBYTECODE:'1'}});process.exitCode=result.status??1;
