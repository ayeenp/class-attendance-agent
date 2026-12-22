"""Install (or update) the caa -> Mana iMessage relay in YOUR Mana sandbox. Run it there (ask your Mana: "run
integrations/mana/install.py from the class-attendance-agent repo"):

    python integrations/mana/install.py            # install or update, print the notify URL
    python integrations/mana/install.py --url      # print the notify URL again
    python integrations/mana/install.py --test     # send one test message to your phone through the public URL
    python integrations/mana/install.py --rotate   # new secret (old laptop configs stop working), print the new URL
    python integrations/mana/install.py --remove   # stop and remove the relay

What it sets up (all of it survives sandbox restarts):
  /workspace/.caa-mana-relay/relay.py      a copy of relay.py (so a repo checkout can be deleted)
  /workspace/.caa-mana-relay/secret        the shared secret (mode 600; outside any git checkout; never printed in logs)
  /workspace/.caa-mana-relay/config.json   port and secret path
  daemon caa-notify                        supervised by Mana, restarted after crashes and on every sandbox start
  ingress route + webhook caa-notify       a public URL that does not expire; Mana passes requests to the relay,
                                           which checks the secret on every one
The notify URL it prints is an Apprise JSON URL, jsons://<host>/<path>?+X-Caa-Token=<secret>, which you give to
caa on your laptop: caa setup --notify "<that URL>", then caa doctor --send-test."""
import argparse, json, os, secrets, shutil, sys, time, urllib.parse

HOME = '/workspace/.caa-mana-relay'
NAME = 'caa-notify'
HERE = os.path.dirname(os.path.abspath(__file__))


def notify_url(webhook_url, secret):
    u = urllib.parse.urlparse(webhook_url)
    scheme = 'jsons' if u.scheme == 'https' else 'json'
    return '%s://%s%s?+X-Caa-Token=%s' % (scheme, u.netloc, u.path.rstrip('/') or '/', secret)


def webhook_url():
    from ingress.utils import get_webhooks
    w = get_webhooks()
    items = w.items() if isinstance(w, dict) else ((x.get('service'), x) for x in (w or []))
    for k, v in items:
        if k == NAME or (isinstance(v, dict) and v.get('service') == NAME):
            return v.get('url') if isinstance(v, dict) else v
    return None


def install(rotate=False):
    from ingress.utils import free_port, register_ingress, register_webhook
    from daemon.utils import update_daemon
    os.makedirs(HOME, exist_ok=True); os.chmod(HOME, 0o700)
    sf = os.path.join(HOME, 'secret')
    if rotate or not os.path.exists(sf):
        with open(sf, 'w') as f:
            f.write(secrets.token_urlsafe(32))
    os.chmod(sf, 0o600)
    cf = os.path.join(HOME, 'config.json')
    cfg = json.load(open(cf)) if os.path.exists(cf) else {}
    cfg.setdefault('port', free_port()); cfg['secret_file'] = sf
    json.dump(cfg, open(cf, 'w'), indent=1)
    shutil.copyfile(os.path.join(HERE, 'relay.py'), os.path.join(HOME, 'relay.py'))
    update_daemon(NAME, 'python %s/relay.py --config %s' % (HOME, cf))
    import subprocess   # update_daemon leaves an unchanged config running: restart so new relay code is used
    subprocess.run(['supervisorctl', 'restart', NAME], capture_output=True, timeout=60)
    register_ingress(NAME, cfg['port'])
    url = webhook_url()
    if not url:
        r = register_webhook(NAME, verify={'scheme': 'none'})   # the relay checks the shared secret itself
        url = r.get('url') if isinstance(r, dict) else r
    return notify_url(url, open(sf).read().strip())


def test(url):
    import apprise
    a = apprise.Apprise()
    if not a.add(url):
        sys.exit('Apprise could not load the notify URL')
    ok = a.notify(title='Class Attendance Agent', body='Test from the Mana relay installer. If you see this on your phone, it works.')
    print('sent' if ok else 'NOT delivered (see: tail /workspace/.mana/supervisord/logs/%s.err.log)' % NAME)
    return ok


def remove():
    from ingress.utils import unregister_ingress, unregister_webhook
    from daemon.utils import stop_daemon
    for f in (lambda: unregister_webhook(NAME), lambda: unregister_ingress(NAME), lambda: stop_daemon(NAME)):
        try:
            f()
        except Exception as e:
            print('note:', e)
    shutil.rmtree(HOME, ignore_errors=True)
    print('removed')


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group()
    g.add_argument('--url', action='store_true'); g.add_argument('--test', action='store_true')
    g.add_argument('--rotate', action='store_true'); g.add_argument('--remove', action='store_true')
    a = ap.parse_args()
    if a.remove:
        remove()
    elif a.url or a.test:
        sf = os.path.join(HOME, 'secret'); w = webhook_url()
        if not (os.path.exists(sf) and w):
            sys.exit('not installed: run python integrations/mana/install.py')
        u = notify_url(w, open(sf).read().strip())
        test(u) if a.test else print(u)
    else:
        u = install(rotate=a.rotate)
        time.sleep(1)
        print(u)
