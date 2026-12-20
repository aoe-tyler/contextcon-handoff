"""Two-process synthetic handoff check. Offline mode is an HTTP test double."""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .interop import local_url
from .meko import AgentSession, MekoTransport
from .schema import Decision, HandoffPacket


class Double(BaseHTTPRequestHandler):
    memories = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        name = request['params']['name']
        args = request['params']['arguments']
        if name == 'conversation_create':
            result = {'conversation_id': str(uuid.uuid4())}
        elif name == 'memory_add':
            result = {'memory_id': str(uuid.uuid4())}
            self.server.memories.append({'id': result['memory_id'], 'memory': args['text'], 'datapack_id': args.get('datapack_id')})
        elif name == 'memory_search':
            result = {'results': [m for m in self.server.memories
                       if m['datapack_id'] == args['datapack_id'] and args['query'] in m['memory']]}
        elif name == 'memory_get_all':
            key = 'promoted_memories' if args['promoted'] else 'memories'
            rows = [] if args['promoted'] else [
                {'id': m['id'], 'data': m['memory']} for m in self.server.memories
                if args['datapack_id'] == m['datapack_id']]
            result = {key: rows, 'total': len(rows)}
        elif name == 'context_search':
            result = {'results': {'memory': [m for m in self.server.memories
                       if m['datapack_id'] == args.get('datapack_id') and args['query'] in m['memory']]}}
        elif name == 'conversation_add_message':
            result = {'ok': True}
        else:
            self.send_error(400)
            return
        body = json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': {'content': [
            {'type': 'text', 'text': json.dumps(result)}]}}).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def session(agent, args):
    transport = MekoTransport(url=args.url, meko_home=args.meko_home, meko_bin=args.meko_bin)
    return AgentSession(agent, args.datapack, transport)


def child(args):
    s = session('interop-' + args.role, args)
    if args.role == 'a':
        p = HandoffPacket(task_id=args.task, title='Synthetic uppercase task', claimed_by='interop-a',
                          next_steps=['uppercase:' + args.value],
                          decisions=[Decision('uppercase', args.reason)])
        if not s.write_handoff(p):
            raise RuntimeError('missing memory ID')
        print('A published')
    else:
        p, _, _ = s.read_task_handoff(args.task, args.task)
        if p is None or p.task_id != args.task:
            raise RuntimeError('matching packet not found')
        if len(p.next_steps) != 1 or len(p.decisions) != 1:
            raise RuntimeError('unexpected packet shape')
        step, decision = p.next_steps[0], p.decisions[0]
        match = re.fullmatch(r'uppercase:([a-z0-9]+)', step)
        if not match or decision.decision != 'uppercase' or decision.reason != 'uppercase makes the result deterministic':
            raise RuntimeError('step or rationale is unsupported')
        print(json.dumps({'task': p.task_id, 'step': step, 'reason': decision.reason,
                          'output': match.group(1).upper()}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['offline', 'real'], default='offline')
    parser.add_argument('--url', type=local_url, default='http://127.0.0.1:7777/mcp')
    parser.add_argument('--datapack', default=None)
    parser.add_argument('--meko-bin', default='~/.local/bin/meko')
    parser.add_argument('--meko-home')
    parser.add_argument('--bad-reason', action='store_true', help='negative control: expect a nonzero exit')
    parser.add_argument('--role', choices=['a', 'b'], help=argparse.SUPPRESS)
    parser.add_argument('--task', help=argparse.SUPPRESS)
    parser.add_argument('--value', help=argparse.SUPPRESS)
    parser.add_argument('--reason', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.role:
        child(args)
        return
    server = thread = None
    env = os.environ.copy()
    try:
        if args.mode == 'offline':
            server = ThreadingHTTPServer(('127.0.0.1', 0), Double)
            server.memories = []
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            args.url = 'http://127.0.0.1:%d/mcp' % server.server_port
            args.datapack = 'offline-test-double'
            env['MEKO_TOKEN'] = 'offline-test-token'
        elif not args.datapack:
            parser.error('real mode requires an existing isolated --datapack ID')
        task = 'interop-' + uuid.uuid4().hex
        value = uuid.uuid4().hex
        base = [sys.executable, '-B', '-m', 'handoff.interop_check', '--url', args.url,
                '--datapack', args.datapack, '--meko-bin', args.meko_bin]
        if args.meko_home:
            base += ['--meko-home', args.meko_home]
        a = base + ['--role', 'a', '--task', task, '--value', value, '--reason',
                    'invalid' if args.bad_reason else 'uppercase makes the result deterministic']
        # B receives only the task locator and connection settings, never A's value or reason.
        b = base + ['--role', 'b', '--task', task]
        subprocess.run(a, env=env, check=True, timeout=90)
        result = subprocess.run(b, env=env, check=True, timeout=90, capture_output=True, text=True)
        data = json.loads(result.stdout)
        if data['output'] != value.upper() or data['task'] != task:
            raise RuntimeError('actual output does not match expected result')
        print('MODE:', 'OFFLINE HTTP TEST DOUBLE (not Meko)' if args.mode == 'offline' else 'REAL MEKO')
        print('A and B completed in separate Python processes; B received only task locator.')
        print('Recovered step:', data['step'])
        print('Recovered reason:', data['reason'])
        print('Actual output:', data['output'])
        print('Assertion: PASS')
    finally:
        if server:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    main()
