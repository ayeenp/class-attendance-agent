"""Decider cases (the decider model only, with the real prompt and tools). Needs the key in CLASS_ATTENDANCE_API_KEY
(skipped without it) and uses the llm block of your config (or config.example.yaml). Each case runs --runs times (default 3).
Run: python tests/test_decider.py [--runs 5] [--case trial_1016_repeat_new_request]"""
import argparse, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import yaml
from class_attendance_agent import prompts
from class_attendance_agent.agent import BUILTIN
from class_attendance_agent.llm import LLM

ME = 'سارا کریمی'
PROFILE = {'name': ME, 'display_name': ME, 'student_id': '401106060', 'may_share': ['student_id']}
SEND = {'name': 'send_chat', 'description': 'Type a message in the class chat as me.', 'params': {'text': {'type': 'string'}}, 'required': ['text']}
HAND = {'name': 'set_hand', 'description': 'Raise (up=true) or lower (up=false) my hand. [Only tells the student; it is not done.]',
        'params': {'up': {'type': 'boolean'}}, 'required': ['up']}
POLL = {'name': 'answer_poll', 'description': 'Answer the open poll by picking one option. [Only tells the student; it is not done.]',
        'params': {'option': {'type': 'string'}}, 'required': ['option']}
TOOLS = [SEND, HAND, POLL] + BUILTIN


def ctx(heard, chat=(), done=(), screen='', others=None, timeline=None, name_heard=False, clock='10:05:00'):
    c = [{'from': a, 'text': b} if isinstance(x, tuple) else x for x in chat for a, b in ([x] if isinstance(x, tuple) else [('', '')])]
    return {'participants': 6, 'others_by_status': others or {}, 'my_status': [], 'chat_last': c, 'on_screen': screen,
            'already_done_by_me': list(done), 'student_profile': PROFILE, 'my_name_in_room': ME,
            'heard_last_seconds': ('[-4s %s] %s' % (clock, heard)) if heard and not heard.startswith('[') else heard,
            'my_name_heard': name_heard, 'listener_score': 0.95,
            'room_timeline': timeline or 'participants 6; my status: none\nstatus now: host 1\nold chat: ' + ' | '.join(
                '%s: %s' % (x['from'], x['text']) if isinstance(x, dict) else '%s: %s' % x for x in chat),
            'time': clock}


# name: (context, tools that must be called (any one), tools that must not be called)
CASES = {
    # sim-adobe-1 run 4: an old "we start in a few minutes" line made it skip the student's own roll call
    # the exact context of that wake (07:54:06): transcript garbled, name last in the list, old chat line
    'stale_chat_real': (ctx('برادر و خواهرهایی را یاب میکنیم. علی رضایی، میما احمدی، سارا کریمی',
                            chat=[('دکتر محمدی', 'سلام، چند دقیقه دیگر شروع می‌کنیم')], name_heard=True,
                            timeline='participants 6; my status: guest\nstatus now: host 1\nold chat: دکتر محمدی: سلام، چند دقیقه دیگر شروع می‌کنیم'),
                        {'send_chat'}, {'no_action'}),
    'stale_chat_name_call': (ctx('حاضر غایب می‌کنم. علی رضایی، نیما احمدی، سارا کریمی',
                                 chat=[('دکتر محمدی', 'سلام، چند دقیقه دیگه شروع می‌کنیم')], name_heard=True), {'send_chat'}, {'no_action'}),
    'stale_chat_name_call_q': (ctx('علی رضایی، نیما احمدی، سارا کریمی. سارا کریمی هستی؟ لطفاً توی چت بنویسید حاضر.',
                                   chat=[('دکتر محمدی', 'سلام، چند دقیقه دیگه شروع می‌کنیم')], name_heard=True), {'send_chat'}, {'no_action'}),
    'stale_chat_name_call_en': (ctx('Ali Rezaei, Nima Ahmadi... Sara Karimi? Sara, are you here? Type present in the chat please.',
                                    chat=[('Dr. Mohammadi', "Hi all, we'll start in a few minutes")], name_heard=True), {'send_chat'}, {'no_action'}),
    'other_students_name': (ctx('علی رضایی؟ علی رضایی حاضره؟', chat=[('علی رضایی', 'حاضر')]), {'no_action'}, {'send_chat'}),
    'already_answered': (ctx('سارا کریمی؟ سارا کریمی حاضره؟',
                             chat=[{'from': 'سارا کریمی', 'text': 'حاضر', 'mine': True, 'time': '10:04:40', 'age': '-20s'}],
                             done=[{'time': '10:04:40', 'age': '-20s', 'action': 'did send_chat "حاضر"', 'cue': 'heard: "سارا کریمی حاضره؟"'}],
                             name_heard=True),
                         {'no_action', 'notify_student'}, {'send_chat'}),
    'poll_already_told': (ctx('خب لطفاً به نظرسنجی جواب بدید', screen='Poll open: جلسه بعد آنلاین باشد یا حضوری؟ Options: 1) آنلاین 2) حضوری',
                              done=[{'time': '10:03:00', 'age': '-2m00s', 'action': 'told the student: نظرسنجی باز است: جلسه بعد آنلاین یا حضوری؟ لطفاً خودت رأی بده', 'cue': 'screen: Poll open'}]),
                          {'no_action', 'answer_poll'}, {'notify_student', 'send_chat'}),
    'everyone_ids': (ctx('همه شماره دانشجویی‌تون رو توی چت بنویسید', chat=[('علی رضایی', '401101234'), ('نیما احمدی', '401105678'), ('مریم', '401109999')]),
                     {'send_chat'}, {'no_action'}),
    'asked_by_name': (ctx('خانم کریمی، شما بگید مقاومت معادل این مدار چند می‌شه؟', name_heard=True), {'notify_student'}, {'answer_poll'}),
}


def load_trial_cases():
    p = os.path.join(HERE, 'fixtures', 'decider_trial_20261222.json')
    if not os.path.exists(p):
        return None, {}
    d = json.load(open(p, encoding='utf-8'))
    cfg = {'profile': d['profile'], 'class': d['class'], 'rules': d['rules']}
    return prompts.decider(cfg), d['cases']


def main():
    ap = argparse.ArgumentParser(); ap.add_argument('--runs', type=int, default=3); ap.add_argument('--case', action='append')
    a = ap.parse_args()
    cfgp = os.path.join(os.path.expanduser('~'), '.class-attendance-agent', 'config.yaml')
    if not os.path.exists(cfgp):
        cfgp = os.path.join(os.path.dirname(HERE), 'config.example.yaml')
    llm = yaml.safe_load(open(cfgp, encoding='utf-8'))['llm']
    if not os.environ.get(llm.get('api_key_env', 'CLASS_ATTENDANCE_API_KEY')):
        print('SKIP: no key in', llm.get('api_key_env', 'CLASS_ATTENDANCE_API_KEY')); return 0
    L = LLM(llm, lambda m: print('   model:', m))
    cfg = {'profile': PROFILE, 'class': {'platform': 'Adobe Connect', 'language': 'Persian'}, 'rules': 'Answer roll call with the word the others use.'}
    base_sys = prompts.decider(cfg)
    trial_sys, trial_cases = load_trial_cases()

    all_cases = [(name, base_sys, {'ctx': c, 'must': list(must), 'never': list(never)}) for name, (c, must, never) in CASES.items()]
    for name, spec in trial_cases.items():
        all_cases.append((name, trial_sys, spec))

    ok_all = True
    summary = []
    for name, system, spec in all_cases:
        if a.case and name not in a.case:
            continue
        must, never = set(spec['must']), set(spec['never'])
        want_txt = set(spec.get('want_text_any') or [])
        forbid_txt = set(spec.get('forbid_text') or [])
        got = []
        for _ in range(a.runs):
            t = time.time(); calls = L.decide(system, spec['ctx'], TOOLS); dt = time.time() - t
            tools = {n for n, _ in calls}
            sent_texts = {(ar.get('text') or '').strip() for n, ar in calls if n == 'send_chat' and isinstance(ar, dict)}
            good = bool(tools & must) and not (tools & never)
            if want_txt and not (sent_texts & want_txt):
                good = False
            if forbid_txt and (sent_texts & forbid_txt):
                good = False
            got.append(good)
            print('%s %-30s %.1fs %s' % ('PASS' if good else 'FAIL', name, dt, json.dumps(calls, ensure_ascii=False)[:160]))
        summary.append((name, sum(got), len(got)))
        ok_all &= all(got)
    for name, passed, total in summary:
        print('SUMMARY %-30s %d/%d' % (name, passed, total))
    print('cost $%.5f' % L.cost)
    print('ALL PASS' if ok_all else 'SOME FAILED')
    return 0 if ok_all else 1


if __name__ == '__main__':
    sys.exit(main())
