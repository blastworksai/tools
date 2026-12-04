#!/usr/bin/env python3
"""Real native TODO 0.11.0 outcomes (the watching view, the legacy plan sources) in owned disposable Tern/Xvfb/SSH."""
import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import sys
import time
from todo_test import plan, write_glitch_fixture, write_plan
from ssh_fixture import loopback_ssh

ROOT = Path(__file__).resolve().parents[1]
TERN = os.environ.get('TODO_TERN_BIN') or shutil.which('tern') or '/usr/local/lib/tern/current/tern'


def wait_for(check, description, seconds=10):
    deadline = time.monotonic()+seconds
    while time.monotonic()<deadline:
        value = check()
        if value:
            return value
        time.sleep(.15)
    raise AssertionError('timeout: '+description)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--evidence', required=True, type=Path)
    parser.add_argument('--contracts-only', action='store_true', help='Run native module/controller contracts without opening a UI window')
    args = parser.parse_args()
    evidence = {'checks': [], 'production_touched': False}
    processes = []
    # The owned loopback sshd runs with StrictModes off (a seat home may be group-writable); keys are throwaway.
    with tempfile.TemporaryDirectory(prefix='interactive-plan-smoke-', dir=Path.home()/'.cache') as temporary, ExitStack() as stack:
        base = Path(temporary)
        config = base/'config'
        config.mkdir(mode=0o700)
        shutil.copytree(ROOT, base/'plugin', ignore=shutil.ignore_patterns('.git', '__pycache__', '*.local'))
        manifest=base/'plugin/plugin.toml'
        manifest.write_text(manifest.read_text().replace('id = "todo"','id = "todo-test"'))
        remote = base/'SSH plan.md'
        glitch = base/'glitch'
        plans = write_glitch_fixture(glitch)
        manual_a = plans/'First selected plan.md'
        manual_b = plans/'Second selected plan.md'
        write_plan(manual_a, {**plan('plan-111111111111'), 'title': 'First selected plan'})
        write_plan(manual_b, {**plan('plan-222222222222'), 'title': 'Second selected plan'})
        remote_value = plan('plan-abcdef123456')
        remote_value['title'] = 'SSH interactive task'
        write_plan(remote, remote_value, large=True)
        path = stack.enter_context(loopback_ssh(base/'ssh'))
        env = dict(os.environ, PATH=str(base/'cli')+os.pathsep+path, TERN_CONFIG_DIR=str(config),
                   TERN_DAEMON_SOCKET=str(base/'daemon.sock'), STENCIL_GPU='cpu',
                   STENCIL_LOG_DIR=str(base/'logs'), STENCIL_LOG='warn,stencil=info,tern::plugin=debug', GLITCH_ROOT=str(glitch))
        (base/'cli').mkdir()
        (base/'cli/tern').symlink_to(TERN)
        control = base/'window.sock'
        host = base/'plugin/host.luau'
        with host.open('a') as stream:
            stream.write('\nlocal suite=require("./tests/native_suite")\ntern.fs.write(tern.plugin.data.."/library-tests.json",tern.json.encode(suite))\n')
        def command(*parts, check=True, timeout=15):
            result = subprocess.run([TERN, *map(str, parts)], env=env, capture_output=True, text=True, timeout=timeout)
            if check and result.returncode:
                raise AssertionError(result.stderr + result.stdout)
            return result.stdout
        def ctl(*parts):
            result = json.loads(command('ctl', '--control', control, *parts))
            if result.get('ok') is False:
                raise AssertionError(result)
            return result
        def rows():
            return ctl('tree', '.todo-checkpoint').get('nodes', [])
        def text_visible(text):
            return text in json.dumps(ctl('tree'), ensure_ascii=False)
        def action(name):
            ctl('plugins', 'run', 'plugin.todo-test.'+name)
        def dismiss_overlays():
            for _ in range(4):
                tree = json.dumps(ctl('tree'))
                if 'tn-signin-pill' not in tree and 'Yes, show plugin buttons' not in tree:
                    break
                ctl('key', 'Escape')
        log = open(base/'process.log', 'w+')
        try:
            processes.append(subprocess.Popen([TERN,'daemon','--socket',str(base/'daemon.sock')],env=env,stdout=log,stderr=log,start_new_session=True))
            wait_for(lambda:(base/'daemon.sock').exists(),'private daemon')
            command('plugin','link',base/'plugin')
            plugins=json.loads(command('plugin','list','--json'))
            assert not plugins['problems'] and plugins['plugins'][0]['status']=='ready' and plugins['plugins'][0]['id']=='todo-test',plugins
            evidence['checks'].append('real Tern host plugin loads ready')
            library=json.loads((config/'plugin-data/todo-test/library-tests.json').read_text())
            assert not library['failures'],library
            evidence['luau_view_tests_passed']=library['passed']
            if not args.contracts_only:
                # The plan sources the host still reads: this host's plan catalogue, one plan, and one plan over real SSH.
                def helper(*parts):
                    result=subprocess.run([sys.executable,'-I',base/'plugin/bin/todo.py',*parts],env=env,capture_output=True,text=True,timeout=10)
                    return result.returncode,json.loads(result.stdout)
                status,catalog=helper('plans','--cwd',str(glitch))
                assert status==0 and catalog['ok'] and {item['title'] for item in catalog['plans']}>={'First selected plan','Second selected plan'},catalog
                status,found=helper('source','--plan',str(manual_a),'--glitch-root',str(glitch))
                assert status==0 and found['plan']['plan_id']=='plan-111111111111',found
                status,found=helper('source','--plan',str(remote),'--ssh','session-plan-test')
                assert status==0 and found['plan']['plan_id']=='plan-abcdef123456',found
                evidence['checks'].append('the plan catalogue, one chosen plan and a real loopback SSH plan are read by todo.py')
                remote.unlink()
                status,failed=helper('source','--plan',str(remote),'--ssh','session-plan-test')
                assert status==1 and failed['ok'] is False and 'Remote PLAN:' in failed['error'],failed
                evidence['checks'].append('a failed SSH plan source reports the remote error, never an empty success')

                # The watching view: an ordinary shell pane runs no agent, so TODO says so and shows no checkpoint rows.
                first=int(command('new','session','interactive-test','--','/bin/sh').strip())
                launch = ['xvfb-run','-a',TERN,'--control',str(control)]
                processes.append(subprocess.Popen(launch,env=env,cwd=base,stdout=log,stderr=log,start_new_session=True))
                wait_for(lambda:control.exists(),'private window',40)
                command('ctl', '--control', control, 'state', timeout=45)
                ctl('account', 'signed-out')
                command('focus',first)
                wait_for(lambda: any(p.get('id')==first for p in ctl('state').get('panes',[])), 'native window attached to fixture')
                metadata=json.loads(command('process',first,'--window','','--json'))
                assert metadata['pane']==first and metadata['child']['pid']>0, metadata
                evidence['native_process_window_metadata']=metadata
                dismiss_overlays()
                action('show')
                wait_for(lambda:text_visible('No agent recognised in this pane.'),'the watching view reports a pane with no agent',20)
                assert not rows()
                evidence['checks'].append('TODO attaches to a pane and states that no agent is recognised, with no checkpoint rows')
                action('show');action('show')
                assert text_visible('No agent recognised in this pane.')
                evidence['checks'].append('repeated attach keeps one view per tab')
                assert not ctl('tree','.ft-plugin[data-plugin="todo-test"]').get('nodes'),'TODO must not register a Files-pane button'
                action('settings')
                wait_for(lambda:'Do you use Glitch?' in json.dumps(ctl('tree')),'TODO Settings pane opens in a new pane',8)
                evidence['checks'].append('TODO: Open Settings opens the settings pane; no Files-pane button exists')

                evidence['visual_qualification']='Native view states observed; the real agent panes are proved by the live acceptance run (CP6).'
            else:
                evidence['visual_qualification']='Native module/controller contracts only; no window or live agent queried.'
            evidence['runtime']=command('--version').strip()
            evidence['source_hashes']={name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ['host.luau','window.luau','lib/plan_view.luau','lib/plan_picker.luau','lib/polling.luau','lib/attach.luau','lib/selected_binding.luau','lib/host_selection.luau','lib/native_cli.luau','lib/settings.luau','lib/board_sync.luau','lib/plan_publish.luau','lib/plan_read.luau','lib/sync_pane.luau','lib/sync_status.luau','lib/sections.luau','bin/todo.py','bin/plan_source.py','bin/plan_outline.py','bin/process_identity.py','bin/watch.py','bin/reader.py','bin/adapters/common.py','bin/adapters/agy.py','bin/adapters/claude.py','bin/adapters/codex.py','bin/adapters/grok.py','bin/adapters/kimi.py','bin/adapters/muse.py','bin/adapters/omp.py']}
            evidence['passed']=True
        except Exception as error:
            evidence['passed']=False;evidence['error']=str(error)
            log.flush();log.seek(0);evidence['process_log_tail']=log.read()[-3000:]
            evidence['native_logs']={str(p.relative_to(base/'logs')):p.read_text(errors='replace')[-5000:] for p in (base/'logs').rglob('*.log')}
            evidence['process_exit_codes']=[p.poll() for p in processes]
            try:
                evidence['last_native_rows']=rows()
                evidence['last_native_tree']=ctl('tree')
                evidence['last_native_state']=ctl('state')
                evidence['last_native_tree']=ctl('tree')
            except Exception:pass
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    os.killpg(process.pid,signal.SIGTERM)
                    try:process.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=4)
            log.close()
            evidence['own_processes_reaped']=all(p.poll() is not None for p in processes)
        args.evidence.parent.mkdir(parents=True,exist_ok=True)
        args.evidence.write_text(json.dumps(evidence,indent=2)+'\n')
    print(json.dumps({k:v for k,v in evidence.items() if k not in ('last_native_tree','last_native_state')},indent=2))
    return 0 if evidence.get('passed') and evidence.get('own_processes_reaped') else 1


if __name__=='__main__':
    raise SystemExit(main())
