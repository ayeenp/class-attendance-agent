"""Who the student is in class, asked once at setup (caa setup) and checked by caa doctor:

  first_name, last_name          in the class's own script (e.g. Persian: آوا / مختاری)
  first_name_en, last_name_en    in Latin letters (Ava / Mokhtari)
  display_name                   the ONE name the agent types when it enters, so the room shows it; the student's choice
                                 (usually one of the two full names above)
  student_id                     their student number ("" when there is none)
  called_by                      every other way the teacher may call them: a nickname, another first name, "Ms. X",
                                 the family name alone, common mispronunciations ([] when there is none)

All of these feed the listener and the decider as "names the student may be called by". Only display_name is typed.
The agent never finds itself in the room by name: each platform marks the student's own participant (and, where it
can, the student's own chat messages); names are only used to recognise when the student is called, and to warn when
someone else in the room has the same or a similar name. Older configs (name, name_variants) keep working."""
import re

# (field, setup flag, question to ask the student)
FIELDS = (
    ('first_name', '--first-name', 'Your first name, in the class\'s own script (e.g. Persian)?'),
    ('last_name', '--last-name', 'Your family name, in the class\'s own script?'),
    ('first_name_en', '--first-name-en', 'Your first name in English (Latin) letters?'),
    ('last_name_en', '--last-name-en', 'Your family name in English (Latin) letters?'),
    ('display_name', '--display-name', 'Which name should the class see when the agent enters (exactly as it should '
                                       'appear in the participant list; e.g. the Persian or the English full name)?'),
    ('student_id', '--student-id', 'Your student number ("none" if there is none)?'),
    ('called_by', '--called-by', 'Any other name the teacher calls you by: a nickname, another first name, "Mr./Ms. '
                                 '<family name>", the family name alone, common mispronunciations ("none" if there is none)?'),
)


def full(first, last):
    return ' '.join(x.strip() for x in (first, last) if x and str(x).strip())


def _list(v):
    if v is None:
        return []
    return [v] if isinstance(v, str) else list(v)


def names(cfg):
    """{'display': the typed name, 'full': full names (for namesake warnings), 'all': every name the student may be
    called by, display first}."""
    p = cfg.get('profile') or {}
    c = cfg.get('class') or {}
    if not isinstance(p, dict):
        p = {}
    fulls = [p.get('display_name'), p.get('name'), full(p.get('first_name'), p.get('last_name')),
             full(p.get('first_name_en'), p.get('last_name_en'))]
    singles = [p.get('first_name'), p.get('last_name'), p.get('first_name_en'), p.get('last_name_en')]
    extra = _list(p.get('called_by')) + _list(p.get('name_variants'))
    clean = lambda xs: [n for n in dict.fromkeys(str(x).strip() for x in xs if x and str(x).strip())]
    display = (c.get('my_name') or p.get('display_name') or p.get('name') or next(iter(clean(fulls)), None))
    allnames = clean([c.get('my_name'), display] + fulls + extra + singles)
    return {'display': display, 'full': clean([display] + fulls), 'all': allnames}


def missing(profile):
    """Identity fields setup has not asked yet, as [{field, flag, ask}]. A field set to "" or [] was asked: none."""
    if isinstance(profile, str) or (isinstance(profile, dict) and profile.get('about') and len(profile) == 1):
        return [{'field': 'profile', 'flag': '--first-name ... --display-name ...',
                 'ask': 'The profile is plain text: give the names as fields so the agent can type and recognise them.'}]
    p = profile or {}
    out = []
    for field, flag, ask in FIELDS:
        v = p.get(field)
        if field == 'called_by' and v is None and p.get('name_variants') is not None:
            continue   # older configs: name_variants answers it
        if field == 'display_name':
            if not (v and str(v).strip()):
                out.append({'field': field, 'flag': flag, 'ask': ask})
            continue
        if v is None:
            out.append({'field': field, 'flag': flag, 'ask': ask})
    return out


NONE = re.compile(r'^\s*(none|no|-|ندارم|هیچ|نه)?\s*$', re.I)


def none_or(v):
    """'none' / '-' / '' -> '' (asked, nothing to give)."""
    return '' if v is None or NONE.match(str(v)) else str(v).strip()
