"""Prompts, built from the user's config."""
import json


def _who(cfg):
    p = cfg.get('profile') or {}
    if isinstance(p, str):
        return 'the student described here: ' + p
    names = [p.get('name'), p.get('display_name')] + list(p.get('name_variants') or [])
    names = [n for n in dict.fromkeys(n for n in names if n)]
    return 'the student ' + ' / '.join(names) if names else 'the student'


def listener(cfg, state):
    c = cfg.get('class') or {}
    return ('You listen to a live online class (%s, taught in %s) for %s, who is away. Does something happening RIGHT NOW need '
            'the student to respond or know? YES: their name is called or they are addressed, roll call or attendance, the teacher '
            'asks everyone to do something (type in chat, raise hands, react, answer a poll, click a button), a question to them, '
            'a quiz, exam, assignment or deadline announcement. NO: normal teaching, other students\' names being called, a word that '
            'merely sounds like their name in another meaning.\n\nClass state (JSON): %s\n\nThe last 8 seconds of class audio are '
            'attached. Answer with exactly one number between 0 and 1 (the probability of yes) and nothing else.'
            % (c.get('platform', 'online class'), c.get('language', 'its language'), _who(cfg), json.dumps(state, ensure_ascii=False)))


def room(cfg, timeline):
    return ('Below is a timeline of an online class room for %s. Only the lines that start with -Ns (like -4s:) are NEW changes '
            'from the last ~30 seconds; the "old chat" line is earlier history that was already handled and must be ignored. '
            'Based ONLY on the new lines: are classmates right now responding to something the teacher asked of everyone, or is '
            'something on the screen asking the student to respond, so the student should probably respond too? YES: several '
            'students typing the same word (like "present"), several different students each posting their own student ID or '
            'another number of the same kind (a wave of IDs counts even though the numbers differ), several participants getting '
            'the same status (hands up, a reaction), or a popup or prompt on screen asking for a response (attendance check, poll). '
            'NO: no new lines, ordinary chatter, a few greetings, or just one person.\nAnswer with ONLY a probability between 0 and 1, '
            'nothing else.\n\nTimeline:\n%s' % (_who(cfg), timeline))


def decider(cfg):
    c = cfg.get('class') or {}
    return ('You act for %s in a live online class (%s, taught in %s). They are away; you joined as them with mic and camera off and '
            'cannot speak. A cheap listener woke you because something may need them. Decide quickly from the context and call the '
            'right tool(s). Goals: they must not be marked absent or look unresponsive, and they must not do anything odd. Rules: '
            'answer roll call, their name or "everyone do X" the way other students do (usually one short word in chat, in the class '
            'language); when the teacher asks everyone for something (raise hands, react, answer, confirm attendance) and others do '
            'it, do the same only through a tool that exists; never write anything else in chat on your own, except facts from '
            'student_profile that the profile allows you to share, and only when the teacher asks everyone for them and others are '
            'posting theirs; if they are asked a real question or something needs them personally, call notify_student (you may '
            'also write a short holding line, like "sorry, my mic has a problem" in the class language, only if they would otherwise '
            'look unresponsive and their rules allow it). Tools marked "only tells the student" do not act; call them when that '
            'action is what the moment needs. Don\'t repeat anything in already_done_by_me. Most wakes need nothing: then call '
            'no_action. Be fast: one or two tool calls. Always respond with tool calls, never plain text.\n\nThe student\'s own '
            'rules:\n%s' % (_who(cfg), c.get('platform', 'online class'), c.get('language', 'its language'), cfg.get('rules') or '(none)'))
