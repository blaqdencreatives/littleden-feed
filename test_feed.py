"""Tests build_feed.py with a fake YouTube, a fake AI and a fake GitHub (no network)."""
import json, os, shutil, tempfile, urllib.parse
import build_feed as bf, screen, review

CALLS, AI_CALLS, GH = [], [], {'issues': {}, 'next': 1}
EXTRA = {}  # playlist -> extra uploads for "next week"


def fake_yt(url):
    CALLS.append(url)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(url.split('?', 1)[1]).items()}
    path = url.split('/v3/')[1].split('?')[0]
    if path == 'channels':
        return {'items': [{'contentDetails': {'relatedPlaylists': {'uploads': 'UU_' + q.get('forHandle', q.get('id', ''))}}}]}
    if path == 'playlistItems':
        pl = q['playlistId'].replace('@', '').replace('UU_', 'U')
        if 'pageToken' not in q:
            items = [{'snippet': {'title': 'Episode %d %s' % (i, pl) + (' - Best of compilation' if i == 7 else ''),
                                  'resourceId': {'videoId': '%s_v%d' % (pl[:24], i)}, 'thumbnails': {'medium': {'url': 'https://i.ytimg.com/x%d.jpg' % i}}}} for i in range(50)]
            items = [{'snippet': {'title': t, 'resourceId': {'videoId': v}, 'thumbnails': {'medium': {'url': 'https://i.ytimg.com/' + v + '.jpg'}}}} for v, t in EXTRA.get(pl[:24], [])] + items
            items.append({'snippet': {'title': 'Private video', 'resourceId': {'videoId': 'priv'}}})
            return {'items': items, 'nextPageToken': 'p2'}
        return {'items': [{'snippet': {'title': 'Trailer', 'resourceId': {'videoId': pl[:24] + '_short'}}}]}
    if path == 'videos':
        assert 'snippet' in q['part']
        out = []
        for vid in q['id'].split(','):
            n = vid.split('_v')[-1]
            base = {'id': vid, 'snippet': {'description': 'A gentle episode.', 'tags': ['kids']}}
            if vid.endswith('_short'):
                base.update(status={'embeddable': True, 'privacyStatus': 'public'}, contentDetails={'duration': 'PT45S'})
            elif n.isdigit() and int(n) % 10 == 3:
                base.update(status={'embeddable': False, 'privacyStatus': 'public'}, contentDetails={'duration': 'PT11M'})
            elif vid == LIVE_ID[0]:
                base.update(status={'embeddable': True, 'privacyStatus': 'public', 'madeForKids': True},
                            contentDetails={'duration': 'PT11M20S'}, liveStreamingDetails={'actualStartTime': 'x'})
            elif n == '8':
                base.update(status={'embeddable': True, 'privacyStatus': 'public', 'madeForKids': True},
                            contentDetails={'duration': 'PT11M', 'contentRating': {'ytRating': 'ytAgeRestricted'}})
            else:
                base.update(status={'embeddable': True, 'privacyStatus': 'public', 'madeForKids': True}, contentDetails={'duration': 'PT11M20S'})
            out.append(base)
        return {'items': out}
    raise AssertionError(url)


AI_MODE = {'fail': False}
LIVE_ID = ['']


def fake_ai(url, headers, body):
    assert url == screen.AI_URL and headers['x-api-key'] == 'AIKEY'
    AI_CALLS.append(body)
    if AI_MODE['fail']:
        raise RuntimeError('overloaded')
    text = body['messages'][0]['content'][0]['text']
    ids = [l.split(': ', 1)[1] for l in text.split('\n') if l.startswith('id: ')]
    titles = [l.split(': ', 1)[1] for l in text.split('\n') if l.startswith('title: ')]
    res = []
    for vid, t in zip(ids, titles):
        if 'LOUD' in t:
            res.append({'id': vid, 'decision': 'block', 'reason': 'busy, loud thumbnail'})
        elif 'Song' in t:
            res.append({'id': vid, 'decision': 'hold', 'reason': 'music video, may be faster-paced'})
        else:
            res.append({'id': vid, 'decision': 'approve', 'reason': 'ordinary calm episode'})
    return {'content': [{'type': 'text', 'text': json.dumps(res)}], 'usage': {'input_tokens': 2000, 'output_tokens': 200}}


COMMENTS = []
def fake_gh(gh, method, path, body=None):
    if method == 'POST' and path.endswith('/comments'):
        COMMENTS.append(body['body']); return {'id': len(COMMENTS)}
    if method == 'POST' and path == 'issues':
        n = GH['next']; GH['next'] += 1
        GH['issues'][n] = {'number': n, 'state': 'open', 'body': body['body'], 'title': body['title']}
        return GH['issues'][n]
    n = int(path.split('/')[1])
    if method == 'GET':
        return GH['issues'][n]
    if method == 'PATCH':
        GH['issues'][n]['body'] = body['body']
        return GH['issues'][n]
    raise AssertionError(path)


bf.http_get, screen.http_post, review.gh_request = fake_yt, fake_ai, fake_gh
gh = {'token': 't', 'repo': 'blaq/littleden-feed'}
work = tempfile.mkdtemp()
cat_path = os.path.join(work, 'catalog.json'); shutil.copy(os.path.join(bf.HERE, 'catalog.json'), cat_path)
rev, out = os.path.join(work, 'review.json'), os.path.join(work, 'public')
run = lambda **kw: bf.main(kw.pop('key', 'TESTKEY'), catalog_path=cat_path, out_dir=out, review_path=rev, gh=gh, **kw)

# 1. First run, fixed checks only
feed = run()
eps = feed['episodes']
assert len(eps) == 20, len(eps)   # Big Comfy Couch and Charlie and Lola have no YouTube source
assert all(len(v) == 43 for v in eps.values()), 'shorts, trailers, private, non-embeddable removed; compilation held; age-restricted blocked'
assert 'UPingu_v7' in feed['blocked'] and 'UPingu_v8' in feed['blocked']
st = json.load(open(rev))
assert st['items']['UPingu_v7']['d'] == 'hold' and 'title mentions' in st['items']['UPingu_v7']['why']
assert st['items']['UPingu_v8']['d'] == 'block'
assert all('search' not in c for c in CALLS), 'never searches YouTube'
body = GH['issues'][1]['body']
assert '## Waiting for you (20)' in body and '- [ ] Approve `UPingu_v7`' in body
assert '## Went live in the last 14 days (0)' in body, 'first-run back catalog is not listed as new'
assert feed['catalogVersion'].startswith('2026.11.30.') and len(feed['catalog']) == 59
print('1 first run: 22 shows x 43 live, 22 held, 22 blocked, review list created')

# 2. Parent ticks boxes -> quick apply run (no YouTube calls)
GH['issues'][1]['body'] = body.replace('- [ ] Approve `UPingu_v7`', '- [x] Approve `UPingu_v7`')
GH['issues'][1]['body'] += '\n- [x] Block `UPingu_v1` · Pingu · Episode 1'
n_calls = len(CALLS)
feed = run(key=None, mode='apply')
assert len(CALLS) == n_calls, 'apply mode does not call YouTube'
ids = [e['id'] for e in feed['episodes']['pingu']]
assert 'UPingu_v7' in ids and 'UPingu_v1' not in ids and 'UPingu_v1' in feed['blocked']
assert '`UPingu_v7`' not in GH['issues'][1]['body'], 'decided items leave the waiting list'
print('2 parent approve + emergency block applied without YouTube calls')

# 3. Next week: new uploads, AI check
EXTRA['UPingu'] = [('UPingu_new1', 'Pingu new episode'), ('UPingu_new2', 'Pingu LOUD special'), ('UPingu_new3', 'Pingu Song time')]
for sid in list(EXTRA): pass
FIRST_YT = len([c for c in CALLS])
feed = run(ai_key='AIKEY')
st = json.load(open(rev))
assert st['items']['UPingu_new1']['d'] == 'approve' and st['items']['UPingu_new1']['by'] == 'ai'
assert st['items']['UPingu_new2']['d'] == 'block' and st['items']['UPingu_new3']['d'] == 'hold'
assert st['items']['UPingu_v7']['by'] == 'parent' and st['items']['UPingu_v1']['d'] == 'block', 'parent decisions kept'
assert st['items']['UPingu_v2']['by'] == 'ai', 'back catalog from before the AI key gets the AI check once'
n_ai = len(AI_CALLS)
assert any(c['type'] == 'image' for c in AI_CALLS[0]['messages'][0]['content']), 'thumbnails are sent'
ids = [e['id'] for e in feed['episodes']['pingu']]
assert ids[0] == 'UPingu_new1' and 'UPingu_new2' not in ids and 'UPingu_new3' not in ids
assert '- [ ] Block `UPingu_new1`' in GH['issues'][1]['body'] and '- [ ] Approve `UPingu_new3`' in GH['issues'][1]['body']
print('3 AI check: new episode live, loud special blocked, song held for a parent')

# 4. AI down -> held, retried next run
EXTRA['UPingu'].append(('UPingu_new4', 'Pingu another episode'))
AI_MODE['fail'] = True
n_ai = len(AI_CALLS)
feed = run(ai_key='AIKEY')
assert len(AI_CALLS) - n_ai == 2, 'already-checked episodes are not sent again'
assert json.load(open(rev))['items']['UPingu_new4']['by'] == 'pending'
assert 'UPingu_new4' not in [e['id'] for e in feed['episodes']['pingu']]
AI_MODE['fail'] = False
feed = run(ai_key='AIKEY')
assert json.load(open(rev))['items']['UPingu_new4']['d'] == 'approve'
print('4 AI outage: new upload held, approved on the next run')

# 5. Removing a show from the catalog removes it from the feed
c = json.load(open(cat_path)); c['shows'] = [s for s in c['shows'] if s['id'] != 'pingu']; json.dump(c, open(cat_path, 'w'))
feed = run(key=None, mode='apply')
assert 'pingu' not in feed['episodes'] and all(s['id'] != 'pingu' for s in feed['catalog'])
print('5 show removed from catalog -> gone from feed')

# 6. Notifications
os.environ['GITHUB_REPOSITORY_OWNER'] = 'blaqdencreatives'
c = json.load(open(cat_path)); shutil.copy(os.path.join(bf.HERE, 'catalog.json'), cat_path)
COMMENTS.clear()
EXTRA['UPingu'] = [('UPingu_l%d' % i, 'Pingu LOUD clip %d' % i) for i in range(6)] + [('UPingu_s1', 'Pingu Song again')]
os.environ['LD_COST_ALERT'] = '0'
real = bf.http_get
def failing(url):
    if 'Numberblocks' in url and 'channels' in url:
        raise RuntimeError('YouTube: channel not found')
    return real(url)
bf.http_get = failing
feed = run(ai_key='AIKEY')
alert = COMMENTS[-1]
assert alert.startswith('@blaqdencreatives Little Den feed alert'), alert[:80]
assert '1 new episode needs you' in alert, alert
assert 'Pingu**: 7 new uploads were held or blocked' in alert, alert
assert 'Numberblocks**: new problem' in alert and 'AI cost this run' in alert
COMMENTS.clear(); os.environ['LD_COST_ALERT'] = '1'
feed = run(ai_key='AIKEY')
assert any('still failing (2 runs in a row)' in c for c in COMMENTS)
assert not any('new episode' in c and 'need' in c for c in COMMENTS), 'no repeat alert for episodes already listed'
COMMENTS.clear(); bf.http_get = real; os.environ['LD_SUMMARY'] = '1'
feed = run(ai_key='AIKEY')
summary = [c for c in COMMENTS if 'weekly summary' in c][0]
assert 'This week: ' in summary and 'were held for you' in summary and 'AI check cost this week' in summary
del os.environ['LD_SUMMARY']
COMMENTS.clear(); AI_MODE['fail'] = True; EXTRA['UPingu'].append(('UPingu_z', 'Pingu ep z'))
feed = run(ai_key='AIKEY'); AI_MODE['fail'] = False
assert any('The AI check failed' in c for c in COMMENTS)
COMMENTS.clear()
feed = run(ai_key='AIKEY')
assert not any('alert' in c and 'need' in c for c in COMMENTS)
print('6 alerts: new held, channel spike, problem (new, repeated), cost, AI failure; weekly summary')

# 7. A video already live in the app turns out to be a live-stream recording -> blocked everywhere next run
LIVE_ID[0] = 'UPingu_v2'
feed = run(ai_key='AIKEY')
assert 'UPingu_v2' in feed['blocked'] and 'UPingu_v2' not in [e['id'] for e in feed['episodes']['pingu']]
assert feed['supportEmail'] == 'hello.littleden@blaqden.com'
print('7 live streams blocked, even if approved before; support email in feed')

# 8. "Approve all from this show": one tick clears every waiting episode of that show
EXTRA['UPingu'] += [('UPingu_all1', 'Pingu 2 hours compilation'), ('UPingu_all2', 'Pingu 3 hours compilation')]
feed = run(ai_key='AIKEY')
st = json.load(open(rev))
waiting = [k for k, v in st['items'].items() if v.get('show') == 'pingu' and v.get('d') == 'hold' and v.get('by') != 'pending' and v.get('seen') == st.get('lastFull')]
assert len(waiting) >= 2, waiting
body = GH['issues'][1]['body']
assert '`show:pingu`' in body, body[:600]
import re as _re
GH['issues'][1]['body'] = _re.sub(r'- \[ \] (Approve all \d+ from \*\*Pingu\*\* `show:pingu`)', r'- [x] \1', body)
assert '- [x] Approve all' in GH['issues'][1]['body'], [l for l in body.splitlines() if 'show:' in l]
feed = run(key=None, mode='apply')
st = json.load(open(rev))
assert all(st['items'][k]['d'] == 'approve' and st['items'][k]['by'] == 'parent' for k in waiting), [(k, st['items'][k]['d']) for k in waiting]
assert '`show:pingu`' not in GH['issues'][1]['body']
print('8 approve all from one show')

assert bf.iso_seconds('PT1H2M3S') == 3723 and screen.rules({'title': 'Peep 2 hours of fun', 'dur': 600}, 600)[0] == 'hold'
size = os.path.getsize(os.path.join(out, 'feed.json'))
print('feed.json size: %.0f KB' % (size / 1024))
print('ALL FEED TESTS PASSED')
