"""Notifications through Apprise (free, open source): desktop (dbus://, macosx://, windows://), ntfy, Telegram, email and
about 100 more. Every URL is checked at startup; failures are reported, never silent. Without URLs it only logs."""


def load(urls):
    """Returns (apprise_object_or_None, [problems])."""
    if not urls:
        return None, []
    import apprise
    a = apprise.Apprise(); bad = []
    for u in urls:
        if not a.add(u):
            hint = ''
            if u.startswith(('dbus', 'kde', 'gnome', 'glib')):
                hint = ' (Linux desktop needs a desktop session plus: pip install dbus-python PyGObject; or use ntfy://<topic>)'
            elif u.startswith('macosx'):
                hint = ' (needs: brew install terminal-notifier)'
            elif u.startswith('windows'):
                hint = ' (needs: pip install pywin32)'
            bad.append('could not load %s%s' % (u.split('://')[0] + '://', hint))
    return (a if len(a) else None), bad


class Notifier:
    def __init__(self, cfg, log, error):
        self.log, self.error = log, error
        self.a, problems = load((cfg or {}).get('urls') or [])
        for p in problems:
            self.error(p)
        self.ok = self.a is not None

    def send(self, title, body):
        if not self.a:
            return False
        try:
            r = self.a.notify(title=title, body=body)
            if not r:
                self.error('notification not delivered: %s' % title)
            return bool(r)
        except Exception as e:
            self.error('notification error %r' % e)
            return False
