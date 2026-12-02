"""Little Den review list: saved decisions (review.json), the GitHub issue parents tick, and the status page."""
import html, json, os, re, urllib.request
from datetime import datetime, timedelta, timezone

ISSUE_TITLE = 'Little Den review list'
MAX_HELD, MAX_RECENT = 120, 80
TICK = re.compile(r'^\s*[-*]\s*\[[xX]\]\s*(Approve|Block)\b[^`]*`([A-Za-z0-9_-]{6,})`', re.M)
SHOW_TICK = re.compile(r'^\s*[-*]\s*\[[xX]\]\s*Approve all\b[^`]*`show:([a-z0-9-]+)`', re.M)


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
    body = iss.get('body') or ''
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    # "Approve all from this show": every episode of that show still waiting on the list.
    for show in set(SHOW_TICK.findall(body)):
        for it in st['items'].values():
            if (it.get('show') == show and it.get('d') == 'hold' and it.get('by') != 'pending'
                    and it.get('seen') == st.get('lastFull')):
                it.update(d='approve', by='parent', why='approved with the whole show by a parent', decided=now)
                done += 1
    for action, vid in TICK.findall(body):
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
    held = sorted((v for v in items.values() if v.get('d') == 'hold' and v.get('by') != 'pending' and v.get('seen') == st.get('lastFull')),
                  key=lambda x: (x.get('show', ''), x.get('n', 0)))
    pending = sum(1 for v in items.values() if v.get('by') == 'pending' and v.get('seen') == st.get('lastFull'))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=14)).strftime('%Y-%m-%dT%H:%M:%SZ')
    recent = sorted((v for v in items.values() if v.get('d') == 'approve' and v.get('by') != 'parent'
                     and not v.get('baseline') and (v.get('at') or '') >= cutoff and v.get('seen') == st.get('lastFull')),
                    key=lambda x: x.get('at', ''), reverse=True)
    out = ['Tick a box and save: the change reaches every Little Den app within about an hour.', '']
    if pending:
        out += ['> %d more episodes are still being checked by the AI. They are not live yet; nothing to do.' % pending, '']
    out.append('## Waiting for you (%d)' % len(held))
    if not held:
        out.append('Nothing waiting. 🎉')
    per_show = {}
    for it in held:
        per_show[it.get('show')] = per_show.get(it.get('show'), 0) + 1
    if len(held) > 1:
        out += ['', 'Trust a show? Clear all of its waiting episodes in one tap:']
        for sid in sorted(per_show, key=lambda k: names.get(k, k)):
            out.append('- [ ] Approve all %d from **%s** `show:%s`' % (per_show[sid], names.get(sid, sid), sid))
        out += ['', 'Or decide one by one:']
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
    held = [v for v in items.values() if v.get('d') == 'hold' and v.get('by') != 'pending' and v.get('seen') == st.get('lastFull')]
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
            '<h1>Little Den feed</h1><p><a href="privacy.html">Privacy policy</a></p><p>Updated %s. <b>%d shows</b> with <b>%d live episodes</b>. %d waiting for a parent, %d blocked, %d shows with problems.</p>'
            '%s<h2>Waiting for a parent</h2><ul>%s</ul>%s' % (
                e(feed['published']), len(feed['episodes']), live, len(held), len(blocked), len(feed.get('problems') or {}),
                ('<p><a href="%s">Open the review list to approve or block →</a></p>' % e(link)) if link else '',
                rows or '<li>Nothing waiting.</li>', ('<h2>Problems</h2><ul>%s</ul>' % probs) if probs else ''))


# ---------------------------------------------------------------- notifications
def comment(st, gh, body):
    """Posts a comment on the review list. GitHub emails / pushes it to the owner (they're @mentioned)."""
    if not gh or not st.get('issue'):
        print('NOTICE:\n' + body)
        return
    try:
        gh_request(gh, 'POST', 'issues/%d/comments' % st['issue'], {'body': body})
    except Exception as e:
        print('could not post notification:', str(e)[:200])


def usd(x):
    return 'less than US$0.01' if x < 0.01 else 'US$%.2f' % x


def _owner(gh):
    o = os.environ.get('GITHUB_REPOSITORY_OWNER') or (gh or {}).get('repo', '/').split('/')[0]
    return ('@' + o + ' ') if o else ''


def notify(st, gh, run, names, prev_problems, weekly):
    """run: facts about this run. Sends an alert comment right away if anything needs attention,
    and the weekly summary on summary days."""
    alerts = []
    if run['new_held']:
        alerts.append('**%d new episode%s need%s you** on this list.' % (run['new_held'], '' if run['new_held'] == 1 else 's', 's' if run['new_held'] == 1 else ''))
    for sid, n in sorted(run['spikes'].items()):
        alerts.append('**%s**: %d new uploads were held or blocked in one run. The channel may have changed; check it before approving.' % (names.get(sid, sid), n))
    for sid, why in sorted(run['problems'].items()):
        tag = 'still failing (2 runs in a row)' if sid in prev_problems else 'new problem'
        alerts.append('**%s**: %s: %s' % (names.get(sid, sid), tag, why))
    if run['shows_checked'] and len(run['problems']) >= run['shows_checked']:
        alerts.append('**Every show failed.** The YouTube key may be revoked or over its daily allowance. Check the Actions log.')
    if run['ai_failed']:
        alerts.append('**The AI check failed %d time%s.** Affected episodes are waiting and will be retried. If this repeats, check your Anthropic credits and key (console.anthropic.com).' % (run['ai_failed'], '' if run['ai_failed'] == 1 else 's'))
    if run['ai_missing']:
        alerts.append('**The AI check is off** (no ANTHROPIC_API_KEY secret). New uploads only get the fixed checks.')
    if run['cost'] > run['cost_alert']:
        alerts.append('**AI cost this run: about %s**, above your alert level of US$%.2f.' % (usd(run['cost']), run['cost_alert']))
    if run['pending']:
        alerts.append('%d episodes are still waiting for the AI check; the next run continues.' % run['pending'])
    if alerts:
        comment(st, gh, _owner(gh) + 'Little Den feed alert\n\n' + '\n'.join('- ' + a for a in alerts))
    if weekly:
        runs = [r for r in st.get('runs', []) if r['at'] >= (datetime.now(timezone.utc) - timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%SZ')]
        comment(st, gh, _owner(gh) + 'Little Den weekly summary\n\n' + '\n'.join('- ' + x for x in [
            'Live now: **%d episodes** across **%d shows**.' % (run['live'], run['live_shows']),
            'This week: %d new episodes went live, %d were held for you, %d were blocked.' % (
                sum(r['new_live'] for r in runs), sum(r['new_held'] for r in runs), sum(r['new_blocked'] for r in runs)),
            'Waiting for you: **%d**.' % run['held_total'],
            'Shows with problems: %s.' % (', '.join(names.get(k, k) for k in run['problems']) or 'none'),
            'AI check cost this week: about **%s** (estimate).' % usd(sum(r['cost'] for r in runs)),
            'Monthly reminder: watch a few minutes of 2 or 3 recent episodes per show. The AI can\'t judge pacing inside a video.' if datetime.now(timezone.utc).day <= 7 else '',
        ] if x))
