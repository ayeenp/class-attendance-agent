"""Final report: numbers from the event log plus a short summary written by the decider model."""
import json, time, collections


def plural(n, one, many=None):
    return '%d %s' % (n, one if n == 1 else (many or one + 's'))


def build(ev, llm, cfg, language, student=None, class_name=None, joined=True, ended_by='user', ended_at=None):
    E = []
    with open(ev.dir + '/events.jsonl', encoding='utf-8') as f:
        for line in f:
            try:
                E.append(json.loads(line))
            except Exception:
                pass
    ended_at = ended_at or time.time()
    k = collections.Counter(e['kind'] for e in E)
    start = next((e for e in E if e['kind'] == 'session_start'), E[0] if E else {'t': time.time()})
    speech = [e for e in E if e['kind'] == 'speech']
    told = [e for e in E if e['kind'] == 'notify' and e.get('about', 'you') == 'you']
    # "What the agent did" comes strictly from this session's action/suggestion/notify events, never replayed chat history.
    acts = sorted([e for e in E if e['kind'] in ('action', 'suggestion')] + told, key=lambda e: e['seq'])
    decisions = [e for e in E if e['kind'] == 'decision']
    nothing = sum(1 for d in decisions if all(c.get('tool') == 'no_action' for c in d.get('calls') or []))
    errors = [e for e in E if e['kind'] == 'error']
    c = cfg.get('class') or {}
    rep = {
        'class': class_name or c.get('name') or c.get('platform'),
        'platform': next((e.get('platform') for e in E if e['kind'] == 'join' and e.get('platform')), None),
        'joined': joined, 'ended_by': ended_by,
        'started': start.get('time'), 'ended': time.strftime('%H:%M:%S', time.localtime(ended_at)),
        'minutes': round((ended_at - start['t']) / 60, 1),
        'checks': k['check'], 'wakes': k['wake'], 'wakes_no_action': nothing, 'skips': k['skip'],
        'skips_by_reason': dict(collections.Counter(e.get('reason') for e in E if e['kind'] == 'skip')),
        'actions': sum(1 for e in E if e['kind'] == 'action' and e.get('outcome', 'done') == 'done'),
        'actions_noop': sum(1 for e in E if e['kind'] == 'action' and e.get('outcome') == 'noop'),
        'actions_failed': sum(1 for e in E if e['kind'] == 'action' and e.get('outcome') == 'failed'),
        'suggestions': k['suggestion'],
        'notifications': sum(1 for e in E if e['kind'] == 'notify' and e.get('delivered')),
        'chat_messages': sum(1 for e in E if e['kind'] == 'chat' and not e.get('history')), 'speech_segments': len(speech), 'errors': len(errors),
        'student': student, 'model_calls': dict(llm.calls), 'cost_usd': round(llm.cost, 5),
        'cost_by_role_usd': {r: round(x, 5) for r, x in llm.cost_by_role.items()},
        'what_the_agent_did': [{'time': e['time'], 'kind': e['kind'], 'what': e.get('summary') or e.get('body') or '',
                                **({'outcome': e['outcome']} if e.get('outcome') else {})} for e in acts],
    }
    summary = ''
    who = student or 'the student'
    if (cfg.get('log') or {}).get('summary', True) and (speech or acts or k['wake']):
        # a transcript line is stamped with when it was SAID (start of its 8 s window), not when it was written down
        tr = '\n'.join('[%s] %s' % (time.strftime('%H:%M:%S', time.localtime(e.get('start') or e['t'])), e['text']) for e in speech)[-14000:]
        # Exclude chat already on screen at (re)join (history=True): its log time is join time, not send time,
        # and replayed own messages are NOT actions of this session. Also avoid duplicating this session's send_chat actions.
        act_texts = {str((e.get('args') or {}).get('text') or '').strip() for e in E if e['kind'] == 'action'}
        chat = '\n'.join('[%s] %s: %s' % (e['time'], ('YOU (in chat)' if e.get('mine') else e.get('from', '')), e.get('text', ''))
                         for e in E if e['kind'] == 'chat' and not e.get('history') and not (e.get('mine') and (e.get('text') or '').strip() in act_texts))[-4000:]
        log = []
        for e in E:
            if e['kind'] == 'wake':
                log.append('[%s] woke (%s, %.2f); heard: %s' % (e['time'], e.get('by'), e.get('score') or 0, (e.get('heard') or '')[-200:]))
            elif e['kind'] == 'decision' and all(x.get('tool') == 'no_action' for x in e.get('calls') or []):
                log.append('[%s] decided nothing was needed: %s' % (e['time'], e.get('reason') or ''))
            elif e['kind'] in ('action', 'suggestion') or e in told:
                log.append('[%s] %s: %s' % (e['time'], e['kind'], e.get('summary') or e.get('body') or ''))
        log = '\n'.join(log)[-6000:]
        try:
            m = llm.chat('decider', [{'role': 'system', 'content': ('The student is %s. ' % who) + 'You write a short after-class report for a student who was away. Write it in %s. Plain words,' % ((cfg.get('log') or {}).get('report_language') or 'English') + ' short bullets, no filler. Start directly with the first section; use "## " headings, never "# ". Sections: "What was taught" (2-5 bullets), "Announcements" (deadlines, quizzes, homework, exam info with dates; write "None heard" if none), "When you were needed" (each time the student was called or asked, and what the agent did about it), "Follow up" (what the student should do now). Base everything only on the transcript and logs; the transcript is machine-made and may have errors, so do not invent details. Times: use only the [HH:MM:SS] times shown in the input, copied exactly, and never make one up. The agent acts AS the student: a chat message it posted is the student\'s answer (one act), never a separate act by the student. Only report actions listed in the Agent log as things the agent did during this session; ignore chat history from before joining. Whether the teacher recorded attendance is unknown unless the teacher says so.'},
                                     {'role': 'user', 'content': 'Class language: %s\n\nTranscript:\n%s\n\nChat (other people; your own messages are listed under the agent log):\n%s\n\nAgent log (wakes, decisions, actions, with exact times):\n%s' % (language, tr or '(none)', chat or '(none)', log or '(nothing)')}],
                         timeout=90, max_tokens=1500, reasoning={'effort': 'none'}, _role='summary')
            import re
            summary = re.sub(r'^#\s', '## ', (m.get('content') or '').strip(), flags=re.M) or '(summary came back empty)'
        except Exception as e:
            summary = '(summary failed: %r)' % e
    rep['summary'] = summary
    rep['model_calls'] = dict(llm.calls); rep['cost_usd'] = round(llm.cost, 5)
    rep['cost_by_role_usd'] = {k_: round(x, 5) for k_, x in llm.cost_by_role.items()}
    rep['date'] = time.strftime('%Y-%m-%d', time.localtime(start['t']))
    md = ['# Class report: %s, %s' % (rep['class'] or 'class', rep['date']), '']
    if not joined:
        md += ['**The agent never got into the class** (%s). Nothing below was heard in the room.' % ended_by.replace('_', ' '), '']
    md += ['%s to %s (%s min, ended: %s). %s, %s (%d needed nothing), %s, %s, %s during class. Cost $%.4f.' % (
              rep['started'], rep['ended'], rep['minutes'], ended_by.replace('_', ' '), plural(rep['checks'], 'check'), plural(rep['wakes'], 'wake'),
              nothing, plural(rep['actions'], 'action'), plural(rep['suggestions'], 'suggestion'), plural(rep['notifications'], 'notification'), rep['cost_usd']), '']
    sk = rep['skips_by_reason']
    if sk:
        parts = []
        if sk.get('already_handled'):
            parts.append('%s on a cue already handled' % plural(sk['already_handled'], 'time'))
        if sk.get('cooldown'):
            parts.append('%s while it was waiting after a wake (cooldown)' % plural(sk['cooldown'], 'time'))
        md += ['A check also fired %s; the decider was not asked then (events of kind "skip").' % ' and '.join(parts), '']
    if rep['actions_noop'] or rep['actions_failed']:
        md += ['Of the actions it tried, %s had nothing to do (already so) and %s failed (see below).' % (
            plural(rep['actions_noop'], 'action'), plural(rep['actions_failed'], 'action')), '']
    if summary:
        md += [summary, '']
    if acts or decisions:
        md += ['## What the agent did', ''] + ['- %s %s: %s' % (a['time'], a['kind'], a.get('summary') or a.get('body') or '') for a in acts]
        if nothing:
            rs = [d.get('reason') or '' for d in decisions if all(c.get('tool') == 'no_action' for c in d.get('calls') or [])]
            rs = [r if len(r) <= 110 else r[:109].rstrip() + '…' for r in dict.fromkeys(x for x in rs if x)][:2]
            md += ['- %s: nothing needed%s' % (plural(nothing, 'wake'), (', e.g. "%s"' % '"; "'.join(rs)) if rs else '')]
        md += ['']
    if llm.calls:
        md += ['## Cost', '', '| Role | Calls | USD |', '|---|---|---|'] + [
            '| %s | %d | %.5f |' % (r, n, llm.cost_by_role.get(r, 0)) for r, n in llm.calls.items()] + ['']
    else:
        md += ['## Cost', '', 'No model calls.', '']
    if errors:
        md += ['## Errors', ''] + ['- %s %s: %s' % (e['time'], e.get('where', ''), (e.get('message') or '')[:200]) for e in errors[:20]] + ['']
    ev.write('report.json', json.dumps(rep, ensure_ascii=False, indent=1))
    ev.write('report.md', '\n'.join(md))
    return rep
