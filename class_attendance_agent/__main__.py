"""python -m class_attendance_agent {run,check,test-llm} -c config.yaml"""
import argparse, os, sys, time, json
import yaml


def load(path):
    cfg = yaml.safe_load(open(path, encoding='utf-8'))
    base = os.path.dirname(os.path.abspath(path))
    a = cfg['class']['adapter']
    for cand in (a, os.path.join(base, a), os.path.join(os.path.dirname(__file__), '..', a)):
        if os.path.exists(cand):
            cfg['class']['adapter'] = cand; break
    return cfg


def make_log(cfg):
    os.makedirs('logs', exist_ok=True)
    f = open(os.path.join('logs', time.strftime('%Y-%m-%d_%H%M') + '.log'), 'a', encoding='utf-8', buffering=1)
    def log(msg, quiet=False):
        line = time.strftime('%H:%M:%S ') + msg
        f.write(line + '\n')
        if not quiet:
            print(line, flush=True)
    return log


def check(cfg):
    from .browser import Browser
    c = cfg['class']
    b = Browser(c.get('cdp_url', 'http://127.0.0.1:9222'), c.get('url_contains', ''), c['adapter'])
    print('tabs:'); [print('  ', u) for u in b.tabs()]
    print('inject:', b.inject())
    d = b.tick()
    if d is None:
        sys.exit('class tab not found')
    print('state:', json.dumps(d.get('state'), ensure_ascii=False, indent=1)[:3000])
    if d.get('err'):
        print('STATE ERROR:', d['err'])
    print('actions:', json.dumps(b.actions(), ensure_ascii=False, indent=1))
    print('recording 12 s ...'); time.sleep(12)
    d = b.tick()
    print('audio sources %s, context %s, chunks %s' % (d['sources'], d['ctxState'], [c['level'] for c in d['c']]))
    if not d['sources'] or d['ctxState'] != 'running':
        print('No audio yet: make sure the class is playing sound in that tab and click once anywhere in it.')
    b.stop()


def test_llm(cfg):
    from .llm import LLM
    from . import prompts
    l = LLM(cfg['llm'], print)
    print('room (should be high):', l.room(prompts.room(cfg, 'participants 20\n-3s: chat +4 [4× "present" (Ali, Sara, Reza, Nima)]')))
    print('decider:', l.decide(prompts.decider(cfg), {'heard_last_seconds': 'OK everyone, please type present in the chat.', 'student_profile': cfg.get('profile')},
          [{'name': 'send_chat', 'description': 'Type a message in the class chat.', 'params': {'text': {'type': 'string'}}, 'required': ['text']},
           {'name': 'no_action', 'description': 'Nothing to do.', 'params': {'reason': {'type': 'string'}}, 'required': ['reason']}]))
    print('cost so far $%.5f' % l.cost)


def main():
    ap = argparse.ArgumentParser(prog='class_attendance_agent')
    ap.add_argument('cmd', choices=['run', 'check', 'test-llm', 'view'])
    ap.add_argument('--port', type=int, default=8787)
    ap.add_argument('-c', '--config', default='config.yaml')
    a = ap.parse_args()
    if a.cmd == 'view':
        from .viewer import serve
        cfg = load(a.config) if os.path.exists(a.config) else {}
        return serve(((cfg.get('log') or {}).get('dir')) or 'logs', a.port)
    cfg = load(a.config)
    if a.cmd == 'check':
        return check(cfg)
    if a.cmd == 'test-llm':
        return test_llm(cfg)
    from .agent import Agent
    try:
        Agent(cfg).run()
    except KeyboardInterrupt:
        print('stopped')


if __name__ == '__main__':
    main()
