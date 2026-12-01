"""Little Den weekly feed.

Reads catalog.json, lists episodes from each show's approved official YouTube channel or playlist
(YouTube Data API v3), and writes public/feed.json for the app to download.

- Never searches YouTube: only the channels/playlists named in catalog.json.
- Keeps only public, embeddable videos at least MIN_SECONDS long (skips trailers and shorts).
- Episode data is refreshed every run (weekly) and the app ignores anything older than 30 days.

Run:  YT_API_KEY=... python build_feed.py
"""
import json, os, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

API = 'https://www.googleapis.com/youtube/v3/'
MIN_SECONDS = 240
MAX_ITEMS = 200
HERE = os.path.dirname(os.path.abspath(__file__))


def http_get(url):
    """Replaced in tests."""
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.loads(r.read().decode('utf-8'))


def api(path, key, **params):
    params['key'] = key
    url = API + path + '?' + urllib.parse.urlencode(params)
    try:
        return http_get(url)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode('utf-8'))['error']['message']
        except Exception:
            msg = str(e)
        raise RuntimeError('YouTube: ' + msg)


def uploads_for(key, **which):
    res = api('channels', key, part='contentDetails', **which)
    items = res.get('items') or []
    if not items:
        return None
    return items[0]['contentDetails']['relatedPlaylists'].get('uploads')


def list_playlist(key, playlist, match, found):
    page, pages = None, 0
    while True:
        params = dict(part='snippet', maxResults=50, playlistId=playlist)
        if page:
            params['pageToken'] = page
        res = api('playlistItems', key, **params)
        for it in res.get('items') or []:
            sn = it.get('snippet') or {}
            title = sn.get('title', '')
            if title in ('Private video', 'Deleted video'):
                continue
            if match and not re.search(match, title, re.I):
                continue
            vid = (sn.get('resourceId') or {}).get('videoId')
            if not vid or vid in found:
                continue
            th = sn.get('thumbnails') or {}
            thumb = (th.get('medium') or th.get('high') or th.get('default') or {}).get('url', '')
            found[vid] = {'id': vid, 'title': title, 'thumb': thumb}
            if len(found) >= MAX_ITEMS:
                return
        page = res.get('nextPageToken')
        pages += 1
        if not page or pages >= 4:
            return


ISO = re.compile(r'P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$')


def iso_seconds(d):
    m = ISO.match(d or '')
    if not m:
        return 0
    d_, h, mi, s = (int(x) if x else 0 for x in m.groups())
    return d_ * 86400 + h * 3600 + mi * 60 + s


def episodes_for(key, specs):
    found = {}
    for spec in specs:
        if 'p' in spec:
            playlist = spec['p']
        elif 'h' in spec:
            playlist = uploads_for(key, forHandle=spec['h'])
        elif 'c' in spec:
            playlist = uploads_for(key, id=spec['c'])
        else:
            playlist = None
        if playlist:
            list_playlist(key, playlist, spec.get('m'), found)
        if len(found) >= MAX_ITEMS:
            break
    ids = list(found)
    keep = []
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        res = api('videos', key, part='contentDetails,status', id=','.join(chunk))
        ok = {}
        for v in res.get('items') or []:
            st = v.get('status') or {}
            if not st.get('embeddable') or st.get('privacyStatus') != 'public':
                continue
            secs = iso_seconds((v.get('contentDetails') or {}).get('duration'))
            if secs < MIN_SECONDS:
                continue
            item = dict(found[v['id']]); item['dur'] = secs
            ok[v['id']] = item
        keep += [ok[x] for x in chunk if x in ok]
    return keep


def main(key, catalog_path=None, out_dir=None):
    catalog_path = catalog_path or os.path.join(HERE, 'catalog.json')
    out_dir = out_dir or os.path.join(HERE, 'public')
    cat = json.load(open(catalog_path, encoding='utf-8'))
    episodes, problems = {}, {}
    for show in cat['shows']:
        if not show.get('yt'):
            continue
        try:
            eps = episodes_for(key, show['yt'])
            if eps:
                episodes[show['id']] = eps
            else:
                problems[show['id']] = 'no playable episodes found'
        except Exception as e:
            problems[show['id']] = str(e)[:200]
        time.sleep(0.05)
    feed = {
        'feedVersion': 1,
        'generated': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'catalogVersion': cat['catalogVersion'],
        'catalog': cat['shows'],
        'episodes': episodes,
        'problems': problems,
    }
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'feed.json'), 'w', encoding='utf-8') as f:
        json.dump(feed, f, ensure_ascii=False, separators=(',', ':'))
    with open(os.path.join(out_dir, 'index.html'), 'w', encoding='utf-8') as f:
        f.write('<!doctype html><meta charset="utf-8"><title>Little Den feed</title>'
                '<p>Little Den weekly feed. Generated %s. %d shows with episodes, %d with problems.</p>'
                % (feed['generated'], len(episodes), len(problems)))
    print('feed.json: %d shows, %d episodes, %d problems' % (len(episodes), sum(len(v) for v in episodes.values()), len(problems)))
    for k, v in problems.items():
        print('  problem:', k, '-', v)
    return feed


if __name__ == '__main__':
    key = os.environ.get('YT_API_KEY', '').strip()
    if not key:
        sys.exit('Set YT_API_KEY (a Google API key with YouTube Data API v3 enabled).')
    main(key)
