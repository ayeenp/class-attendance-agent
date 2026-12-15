"""Final report: numbers from the event log plus a short summary written by the decider model."""
import json, time, collections


def build(ev, llm, cfg, language):
    E = []
    with open(ev.dir + '/events.jsonl', encoding='utf-8') as f:
        for line in f:
            try:
                E.append(json.loads(line))
            except Exception:
                pass
    k = collections.Counter(e['kind'] for e in E)
    start = next((e for e in E if e['kind'] == 'session_start'), E[0] if E else {'t': time.time()})
    speech = [e for e in E if e['kind'] == 'speech']
    acts = [e for e in E if e['kind'] in ('action', 'suggestion', 'notify')]
    errors = [e for e in E if e['kind'] == 'error']
    rep = {
        'class': (cfg.get('class') or {}).get('name') or (cfg.get('class') or {}).get('platform'),
        'started': start.get('time'), 'ended': time.strftime('%H:%M:%S'),
        'minutes': round((time.time() - start['t']) / 60, 1),
        'checks': k['check'], 'wakes': k['wake'], 'actions': k['action'], 'suggestions': k['suggestion'],
        'notifications': k['notify'], 'chat_messages': k['chat'], 'speech_segments': len(speech), 'errors': len(errors),
        'model_calls': dict(llm.calls), 'cost_usd': round(llm.cost, 5),
        'cost_by_role_usd': {r: round(c, 5) for r, c in llm.cost_by_role.items()},
        'what_the_agent_did': [{'time': e['time'], 'kind': e['kind'], 'what': e.get('summary') or e.get('body') or ''} for e in acts],
    }
    summary = ''
    if (cfg.get('log') or {}).get('summary', True) and (speech or acts):
        tr = '\n'.join('[%s] %s' % (e['time'], e['text']) for e in speech)[-14000:]
        did = '\n'.join('[%s] %s: %s' % (a['time'], a['kind'], a.get('summary') or a.get('body') or '') for a in acts)
        chat = '\n'.join('[%s] %s: %s' % (e['time'], e.get('from', ''), e.get('text', '')) for e in E if e['kind'] == 'chat')[-4000:]
        try:
            m = llm.chat('decider', [{'role': 'system', 'content': 'You write a short after-class report for a student who was away. Write it in %s. Plain words,' % ((cfg.get('log') or {}).get('report_language') or 'English') + ' short bullets, no filler. Sections: "What was taught" (2-5 bullets), "Announcements" (deadlines, quizzes, homework, exam info with dates; write "None heard" if none), "When you were needed" (each time the student was called or asked, and what was done), "Follow up" (what the student should do now). Base everything only on the transcript and logs; the transcript is machine-made and may have errors, so do not invent details.'},
                                     {'role': 'user', 'content': 'Class language: %s\n\nTranscript:\n%s\n\nChat:\n%s\n\nWhat the agent did:\n%s' % (language, tr or '(none)', chat or '(none)', did or '(nothing)')}],
                         timeout=90, max_tokens=1500, reasoning={'effort': 'none'})
            summary = (m.get('content') or '').strip() or '(summary came back empty)'
        except Exception as e:
            summary = '(summary failed: %r)' % e
    rep['summary'] = summary
    md = ['# Class report: %s' % (rep['class'] or 'class'), '',
          '%s to %s (%s min). %d checks, %d wakes, %d actions, %d suggestions, %d notifications. Cost $%.4f.' % (
              rep['started'], rep['ended'], rep['minutes'], rep['checks'], rep['wakes'], rep['actions'], rep['suggestions'], rep['notifications'], rep['cost_usd']), '']
    if summary:
        md += [summary, '']
    if acts:
        md += ['## What the agent did', ''] + ['- %s %s: %s' % (a['time'], a['kind'], a.get('summary') or a.get('body') or '') for a in acts] + ['']
    md += ['## Cost', '', '| Role | Calls | USD |', '|---|---|---|'] + [
        '| %s | %d | %.5f |' % (r, n, llm.cost_by_role.get(r, 0)) for r, n in llm.calls.items()] + ['']
    if errors:
        md += ['## Errors', ''] + ['- %s %s: %s' % (e['time'], e.get('where', ''), e.get('message', '')[:200]) for e in errors[:20]] + ['']
    ev.write('report.json', json.dumps(rep, ensure_ascii=False, indent=1))
    ev.write('report.md', '\n'.join(md))
    return rep
