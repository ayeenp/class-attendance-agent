"""Prompts, built from the user's config."""
import json
from . import identity

ROOM = 'You watch the chat and participant list of a live online class for a student who is away. Below are the changes in the last ~30 seconds. Lines starting with -Ns are NEW; the "old chat" line is history, ignore it.\nQuestion: are SEVERAL classmates (3 or more) right now giving the same kind of response, which usually means the teacher asked everyone for it, so the student should probably respond too? Examples of YES: several people typing the same word (like "present", "here", "حاضر"), several different people each posting a number of the same kind (student IDs), several people getting the same status (hands up, a reaction), or a prompt on screen asking for a response. NO: no new lines, normal chatter, one or two people.\nReply with one number from 0 to 1: your probability of YES. Nothing else.\n\nChanges:\n%s'


def _who(cfg):
    p = cfg.get('profile') or {}
    if isinstance(p, str):
        return 'the student described here: ' + p
    n = identity.names(cfg)
    if not n['all']:
        return 'the student'
    return 'the student shown in the room as "%s" (names the teacher may call them by: %s)' % (n['display'], ' / '.join(n['all']))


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
    """Name-free on purpose: a non-Latin student name in this prompt made some models answer 0 (test round 1)."""
    return ROOM % timeline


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
            'action is what the moment needs. What is said NOW wins over older context: heard_last_seconds is the latest audio '
            '(the end of it is the most recent); if the student\'s name is called there or something is asked of them or of '
            'everyone (my_name_heard is a hint that their name was heard), answer it even if older chat or the timeline says the '
            'class has not started yet or nothing is happening (other students\' names called before theirs in a roll call '
            'do not change that). But never answer the same call twice: if already_done_by_me shows you answered it in the last '
            'few minutes (e.g. your "present" is in the chat), do not post again; if the teacher keeps calling the name, '
            'notify_student once instead. Don\'t repeat anything in already_done_by_me (and do not tell the student again about '
            'something already told, such as a poll that is still open). Most wakes need nothing: then call '
            'no_action. Who is who: my_name_in_room is the name the room shows for the student\'s own participant, found by the '
            'platform\'s own "this is me" marker; chat lines with "mine": true are the student\'s own (posted by you). Anyone '
            'in namesakes_in_room has the same or a similar name but is another person: their messages, hands and answers '
            'are not the student\'s, and a call of that name may be for either of them (if unsure, notify_student). '
            'Be fast: one or two tool calls. Always respond with tool calls, never plain text.\n\nThe student\'s own '
            'rules:\n%s' % (_who(cfg), c.get('platform', 'online class'), c.get('language', 'its language'), cfg.get('rules') or '(none)'))
