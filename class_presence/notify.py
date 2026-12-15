"""Notifications through Apprise (free, open source): desktop (dbus://, macosx://, windows://), ntfy, Telegram, email and
about 100 more. Without URLs it only prints."""


class Notifier:
    def __init__(self, cfg, log):
        self.log = log
        self.urls = (cfg or {}).get('urls') or []
        self.a = None
        if self.urls:
            import apprise
            self.a = apprise.Apprise()
            for u in self.urls:
                self.a.add(u)

    def send(self, title, body):
        self.log('NOTIFY %s | %s' % (title, body))
        if self.a:
            try:
                if not self.a.notify(title=title, body=body):
                    self.log('notification failed (check notify.urls)')
            except Exception as e:
                self.log('notification error %r' % e)
