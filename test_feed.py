"""Tests build_feed.py with a fake YouTube (no network)."""
import json, os, tempfile, urllib.parse, build_feed as bf

CALLS = []
def fake(url):
    CALLS.append(url)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(url.split('?', 1)[1]).items()}
    path = url.split('/v3/')[1].split('?')[0]
    if path == 'channels':
        return {'items': [{'contentDetails': {'relatedPlaylists': {'uploads': 'UU_' + q.get('forHandle', q.get('id', ''))}}}]}
    if path == 'playlistItems':
        pl = q['playlistId'].replace('@', '').replace('UU_', 'U')
        if 'pageToken' not in q:
            items = [{'snippet': {'title': 'Episode %d %s' % (i, pl), 'resourceId': {'videoId': '%s_v%d' % (pl[:6], i)}, 'thumbnails': {'medium': {'url': 'https://i.ytimg.com/x%d.jpg' % i}}}} for i in range(50)]
            items.append({'snippet': {'title': 'Private video', 'resourceId': {'videoId': 'priv'}}})
            return {'items': items, 'nextPageToken': 'p2'}
        return {'items': [{'snippet': {'title': 'Trailer', 'resourceId': {'videoId': pl[:6] + '_short'}}}]}
    if path == 'videos':
        out = []
        for vid in q['id'].split(','):
            n = vid.split('_v')[-1]
            if vid.endswith('_short'):
                out.append({'id': vid, 'status': {'embeddable': True, 'privacyStatus': 'public'}, 'contentDetails': {'duration': 'PT45S'}})
            elif n.isdigit() and int(n) % 10 == 3:
                out.append({'id': vid, 'status': {'embeddable': False, 'privacyStatus': 'public'}, 'contentDetails': {'duration': 'PT11M'}})
            else:
                out.append({'id': vid, 'status': {'embeddable': True, 'privacyStatus': 'public'}, 'contentDetails': {'duration': 'PT11M20S'}})
        return {'items': out}
    raise AssertionError(url)

bf.http_get = fake
out = tempfile.mkdtemp()
feed = bf.main('TESTKEY', out_dir=out)
eps = feed['episodes']
print('shows with episodes:', len(eps), '| per show:', len(eps['pingu']), '| total calls:', len(CALLS))
assert len(eps) == 22
assert all(len(v) == 45 for v in eps.values()), 'trailers, shorts, private and non-embeddable videos removed'
assert eps['pingu'][0]['dur'] == 680 and eps['pingu'][0]['thumb'].startswith('https://i.ytimg.com/')
assert 'catalog' in feed and len(feed['catalog']) == 59
assert all('search' not in c for c in CALLS), 'never searches YouTube'
assert bf.iso_seconds('PT1H2M3S') == 3723 and bf.iso_seconds('P0D') == 0
size = os.path.getsize(os.path.join(out, 'feed.json'))
print('feed.json size: %.0f KB' % (size / 1024))
print('ALL FEED TESTS PASSED')
