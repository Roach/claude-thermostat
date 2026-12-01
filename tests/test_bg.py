"""Background-task tracking: _lib.bg_* unit cases plus end-to-end hook runs.

Synthetic fixtures only. Run via check.sh or:  /usr/bin/python3 tests/test_bg.py
"""
import json, os, subprocess, sys, tempfile, time
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from _lib import bg_update, bg_live

def iso(t): return datetime.fromtimestamp(t, timezone.utc).isoformat().replace('+00:00', 'Z')

def launch(ts, aid='agent1'):
    return {'type': 'user', 'timestamp': iso(ts), 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'Async agent launched'}]},
        'toolUseResult': {'isAsync': True, 'status': 'async_launched', 'agentId': aid}}
def resume(ts, aid='agent1'):
    return {'type': 'user', 'timestamp': iso(ts), 'message': {'content': []},
            'toolUseResult': {'success': True, 'resumedAgentId': aid}}
def bash(ts, tid='bgabc1234'):
    return {'type': 'user', 'timestamp': iso(ts), 'message': {'content': []},
            'toolUseResult': {'stdout': '', 'backgroundTaskId': tid}}
def workflow(ts, tid='wfxyz'):
    return {'type': 'user', 'timestamp': iso(ts), 'message': {'content': [
        {'type': 'tool_result', 'tool_use_id': 't2',
         'content': f'Workflow launched in background. Task ID: {tid}\nSummary: x'}]}}
def note(ts, tid='agent1', status='completed', kind='queue'):
    body = f'<task-notification>\n<task-id>{tid}</task-id>\n<status>{status}</status>\n</task-notification>'
    if kind == 'queue':
        return {'type': 'queue-operation', 'operation': 'enqueue', 'timestamp': iso(ts), 'content': body}
    if kind == 'attach':
        return {'type': 'attachment', 'timestamp': iso(ts),
                'attachment': {'type': 'queued_command', 'prompt': body}}
    return {'type': 'user', 'timestamp': iso(ts), 'message': {'content': [{'type': 'text', 'text': body}]}}

fails = 0
def check(name, got, want):
    global fails
    ok = got == want
    fails += 0 if ok else 1
    print(f'  {"ok" if ok else "FAIL":8} {name}' + ('' if ok else f'  got={got!r} want={want!r}'))

def replay(rows, now, ttl=6 * 3600):
    bg = {}
    for r in rows: bg_update(bg, r, now)
    return len(bg_live(bg, now, ttl))

T = 1_800_000_000
print('bg unit')
check('launch, no completion -> 1', replay([launch(T)], T + 60), 1)
check('launch then completion -> 0', replay([launch(T), note(T + 5)], T + 60), 0)
check('completion via attachment -> 0', replay([launch(T), note(T + 5, kind='attach')], T + 60), 0)
check('completion via user text -> 0', replay([launch(T), note(T + 5, kind='user')], T + 60), 0)
check('duplicate notifications not double counted',
      replay([launch(T), note(T + 5), note(T + 5, kind='attach'), note(T + 6)], T + 60), 0)
check('resume after completion -> 1', replay([launch(T), note(T + 5), resume(T + 9)], T + 60), 1)
check('resume, then second completion -> 0',
      replay([launch(T), note(T + 5), resume(T + 9), note(T + 20)], T + 60), 0)
check('failed / killed / stopped end the task',
      [replay([launch(T), note(T + 1, status=s)], T + 9) for s in ('failed', 'killed', 'stopped')], [0, 0, 0])
check('running status does not end it', replay([launch(T), note(T + 1, status='running')], T + 9), 1)
check('two agents, one done -> 1', replay([launch(T, 'a'), launch(T, 'b'), note(T + 1, 'a')], T + 9), 1)
check('bash + workflow launches counted', replay([bash(T), workflow(T)], T + 9), 2)
check('bash completion', replay([bash(T), note(T + 1, 'bgabc1234')], T + 9), 0)
check('sync agent (no async_launched) ignored',
      replay([{'type': 'user', 'message': {'content': []}, 'toolUseResult': {'status': 'completed', 'agentId': 'x'}}], T), 0)
check('TTL expiry', replay([launch(T)], T + 6 * 3600 + 1), 0)
check('inside TTL', replay([launch(T)], T + 6 * 3600 - 1), 1)
check('TTL 0 disables', replay([launch(T)], T + 1, ttl=0), 0)
check('resume refreshes TTL', replay([launch(T), resume(T + 5 * 3600)], T + 7 * 3600), 1)

print('bg hook end-to-end')
HOOK = os.path.join(ROOT, 'claude-thermostat.sh')
SID = '11111111-2222-3333-4444-555555555555'

def run_hook(home, tpath, env_extra=None, now=None):
    env = dict(os.environ, HOME=home, CLAUDE_THERMOSTAT_COST_CENTS='1', CLAUDE_THERMOSTAT_COOLDOWN_TURNS='0')
    env.pop('CLAUDE_THERMOSTAT_DISABLE', None)
    env.update(env_extra or {})
    hook_in = json.dumps({'session_id': SID, 'transcript_path': tpath, 'stop_hook_active': False})
    p = subprocess.run(['bash', HOOK], input=hook_in, capture_output=True, text=True, env=env)
    return p.returncode, p.stderr

def assistant(ts, mid):  # in_session() drops rows older than the first hook run, so keep these >= now
    return {'type': 'assistant', 'timestamp': iso(ts), 'message': {
        'id': mid, 'model': 'claude-sonnet-4-5', 'content': [],
        'usage': {'input_tokens': 1000, 'cache_creation_input_tokens': 1000,
                  'cache_read_input_tokens': 0, 'output_tokens': 2000}}}

def append(path, rows):
    with open(path, 'a') as f:
        for r in rows: f.write(json.dumps(r) + '\n')

with tempfile.TemporaryDirectory() as home:
    os.makedirs(os.path.join(home, '.claude', 'thermostat'))
    tp = os.path.join(home, 't.jsonl')
    now = time.time()
    append(tp, [assistant(now + 10, 'm1'), launch(now - 90), launch(now - 80, 'agent2')])
    rc, err = run_hook(home, tp)
    check('2 live: exit 2', rc, 2)
    check('2 live: header', '· 2 bg agents' in err, True)
    check('2 live: warning line', '2 background agents still running' in err, True)
    check('2 live: no /clear option', '"/clear' in err, False)
    check('2 live: /compact keeps ids note', 'keep agent IDs and worktree paths' in err, True)
    check('2 live: directive', 'Do not propose /clear' in err, True)
    # second pass: only appended bytes are read; one agent finishes
    append(tp, [assistant(now + 5, 'm2'), note(now - 40, 'agent1')])
    rc, err = run_hook(home, tp)
    check('incremental: 1 live', '· 1 bg agents' in err, True)
    sf = os.path.join(home, '.claude', 'thermostat', SID + '.json')
    check('incremental: persisted in tx.bg', sorted(json.load(open(sf))['tx']['bg']), ['agent2'])
    # third pass: last one finishes -> original behaviour restored
    append(tp, [assistant(now + 3, 'm3'), note(now - 20, 'agent2', kind='attach')])
    rc, err = run_hook(home, tp)
    check('N=0: no bg header', 'bg agents' in err, False)
    check('N=0: /clear option back', '"/clear' in err, True)
    check('N=0: no directive', 'Do not propose /clear' in err, False)
    # resume after completion
    append(tp, [assistant(now + 1, 'm4'), resume(now - 5, 'agent2')])
    rc, err = run_hook(home, tp)
    check('resume: 1 live again', '· 1 bg agents' in err, True)
    # truncated transcript -> full re-scan from byte 0
    open(tp, 'w').close()
    append(tp, [assistant(now + 10, 'm1'), launch(now - 90, 'agentX')])
    rc, err = run_hook(home, tp)
    check('full re-scan after truncation', '· 1 bg agents' in err, True)
    check('re-scan dropped stale ids', sorted(json.load(open(sf))['tx']['bg']), ['agentX'])
    # TTL via env: a 1-minute TTL expires an agent launched 90s ago
    rc, err = run_hook(home, tp, {'CLAUDE_THERMOSTAT_BG_TTL_MIN': '1'})
    check('TTL expiry in hook', 'bg agents' in err, False)

print()
sys.exit(1 if fails else 0)
