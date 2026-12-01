"""Little Den review list: saved decisions (review.json), the GitHub issue parents tick, and the status page."""
import html, json, os, re, urllib.request
from datetime import datetime, timedelta, timezone

ISSUE_TITLE = 'Little Den review list'
MAX_HELD, MAX_RECENT = 120, 80
TICK = re.compile(r'^\s*[-*]\s*\[[xX]\]\s*(Approve|Block)\b[^`]*`([A-Za-z0-9_-]{6,})`', re.M)


def load(path):
    try:
        st = json.load(open(path, encoding='utf-8'))
    except (OSError, ValueError):
        st = {}
    st.setdefault('version', 1)
    st.setdefault('items', {})
    return st


def save(st, path):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(st, f, ensure_ascii=False, indent=0, sort_keys=True)
        f.write('\n')


# ---------------------------------------------------------------- GitHub
def github_from_env():
    tok, repo = os.environ.get('GITHUB_TOKEN'), os.environ.get('GITHUB_REPOSITORY')
    return {'token': tok, 'repo': repo} if tok and repo else None


def gh_request(gh, method, path, body=None):
    """Replaced in tests."""
    req = urllib.request.Request('https://api.github.com/repos/%s/%s' % (gh['repo'], path),
                                 data=json.dumps(body).encode('utf-8') if body is not None else None, method=method,
                                 headers={'Authorization': 'Bearer ' + gh['token'], 'Accept': 'application/vnd.github+json',
                                          'Content-Type': 'application/json', 'User-Agent': 'littleden-feed'})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode('utf-8') or 'null')


def _issue(st, gh):
    n = st.get('issue')
    if not n:
        return None
    try:
        iss = gh_request(gh, 'GET', 'issues/%d' % n)
        return iss if iss and iss.get('state') == 'open' else None
    except Exception:
        return None


def apply_parent_decisions(st, gh):
    """Reads ticked boxes on the review issue and records them as the parent's decisions."""
    if not gh:
        return 0
    iss = _issue(st, gh)
    if not iss:
        return 0
    done = 0
    for action, vid in TICK.findall(iss.get('body') or ''):
        it = st['items'].get(vid)
        if not it:
            continue
        d = 'approve' if action == 'Approve' else 'block'
        if it.get('by') == 'parent' and it.get('d') == d:
            continue
        it.update(d=d, by='parent', why='decided by a parent', decided=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
        done += 1
    print('parent decisions applied:', done)
    return done


def _title(it):
    return (it.get('title') or '').replace('`', "'").replace('[', '(').replace(']', ')')


def issue_body(st, names):
    items = st['items']
    held = sorted((v for v in items.values() if v.get('d') == 'hold' and v.get('seen') == st.get('lastFull')),
                  key=lambda x: (x.get('show', ''), x.get('n', 0)))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).strftime('%Y-%m-%dT%H:%M:%SZ')
    recent = sorted((v for v in items.values() if v.get('d') == 'approve' and v.get('by') != 'parent'
                     and not v.get('baseline') and (v.get('at') or '') >= cutoff and v.get('seen') == st.get('lastFull')),
                    key=lambda x: x.get('at', ''), reverse=True)
    out = ['Tick a box and save: the change reaches every Little Den app within about an hour.', '']
    out.append('## Waiting for you (%d)' % len(held))
    if not held:
        out.append('Nothing waiting. 🎉')
    for it in held[:MAX_HELD]:
        out += ['', '**%s** · [%s](https://youtu.be/%s) · %d min' % (names.get(it.get('show'), it.get('show')), _title(it), it['id'], (it.get('dur') or 0) // 60),
                '> %s (%s)' % (it.get('why', ''), {'ai': 'AI', 'rules': 'fixed checks', 'pending': 'not checked yet'}.get(it.get('by'), it.get('by'))),
                '- [ ] Approve `%s`' % it['id'], '- [ ] Block `%s`' % it['id']]
    if len(held) > MAX_HELD:
        out += ['', '…and %d more. They appear here as you clear the list.' % (len(held) - MAX_HELD)]
    out += ['', '## Went live in the last 14 days (%d)' % len(recent), 'Approved by the AI check. Tick **Block** to pull an episode from every app.', '']
    for it in recent[:MAX_RECENT]:
        out.append('- [ ] Block `%s` · %s · [%s](https://youtu.be/%s)' % (it['id'], names.get(it.get('show'), it.get('show')), _title(it), it['id']))
    out += ['', '---', 'To remove a whole show, delete it from `catalog.json`. Every app drops it within about an hour.']
    return '\n'.join(out)


def sync_issue(st, gh, names=None):
    if not gh:
        return
    names = names or st.get('_names') or {}
    body = issue_body(st, names)
    try:
        iss = _issue(st, gh)
        if iss:
            gh_request(gh, 'PATCH', 'issues/%d' % iss['number'], {'body': body})
        else:
            iss = gh_request(gh, 'POST', 'issues', {'title': ISSUE_TITLE, 'body': body})
            st['issue'] = iss['number']
    except Exception as e:
        print('could not update the review list:', str(e)[:200])


# ---------------------------------------------------------------- status page
def page(st, cat, feed, gh):
    names = {s['id']: s['t'] for s in cat['shows']}
    items = st['items']
    held = [v for v in items.values() if v.get('d') == 'hold' and v.get('seen') == st.get('lastFull')]
    blocked = [v for v in items.values() if v.get('d') == 'block']
    live = sum(len(v) for v in feed['episodes'].values())
    link = ('https://github.com/%s/issues/%s' % (gh['repo'], st['issue'])) if gh and st.get('issue') else ''
    e = html.escape
    rows = ''.join('<li><img src="%s" width="120" loading="lazy"> <b>%s</b> · %s<br><small>%s</small></li>' % (
        e(v.get('thumb') or ''), e(names.get(v.get('show'), v.get('show') or '')), e(v.get('title') or ''), e(v.get('why') or ''))
        for v in sorted(held, key=lambda x: x.get('show', ''))[:200])
    probs = ''.join('<li>%s: %s</li>' % (e(names.get(k, k)), e(v)) for k, v in (feed.get('problems') or {}).items())
    return ('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>Little Den feed</title><style>body{font:15px/1.5 system-ui,sans-serif;max-width:860px;margin:24px auto;padding:0 16px}'
            'li{margin:10px 0;list-style:none}img{vertical-align:middle;border-radius:6px;margin-right:8px}</style>'
            '<h1>Little Den feed</h1><p>Updated %s. <b>%d shows</b> with <b>%d live episodes</b>. %d waiting for a parent, %d blocked, %d shows with problems.</p>'
            '%s<h2>Waiting for a parent</h2><ul>%s</ul>%s' % (
                e(feed['published']), len(feed['episodes']), live, len(held), len(blocked), len(feed.get('problems') or {}),
                ('<p><a href="%s">Open the review list to approve or block →</a></p>' % e(link)) if link else '',
                rows or '<li>Nothing waiting.</li>', ('<h2>Problems</h2><ul>%s</ul>' % probs) if probs else ''))
