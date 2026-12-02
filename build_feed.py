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
        res = api('videos', key, part='snippet,contentDetails,status,liveStreamingDetails', id=','.join(chunk))
        ok = {}
        for v in res.get('items') or []:
            st = v.get('status') or {}
            if not st.get('embeddable') or st.get('privacyStatus') != 'public':
                continue
            secs = iso_seconds((v.get('contentDetails') or {}).get('duration'))
            if secs < MIN_SECONDS:
                continue
            sn = v.get('snippet') or {}
            cd = v.get('contentDetails') or {}
            item = dict(found[v['id']]); item['dur'] = secs
            item['desc'] = (sn.get('description') or '')[:600]
            item['tags'] = (sn.get('tags') or [])[:20]
            if 'madeForKids' in st:
                item['madeForKids'] = bool(st.get('madeForKids'))
            item['ageRestricted'] = (cd.get('contentRating') or {}).get('ytRating') == 'ytAgeRestricted'
            # live now, scheduled, or a recording of a live stream (24/7 streams never end gently)
            item['live'] = sn.get('liveBroadcastContent') in ('live', 'upcoming') or 'liveStreamingDetails' in v
            ok[v['id']] = item
        keep += [ok[x] for x in chunk if x in ok]
    return keep


# ---------------------------------------------------------------- review state + GitHub review list
import screen, review

FEED_FIELDS = ('id', 'title', 'thumb', 'dur')


def now_iso():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def weekly_day():
    return os.environ.get('LD_SUMMARY') == '1' or datetime.now(timezone.utc).weekday() == 0


def main(key, catalog_path=None, out_dir=None, review_path=None, mode='full', ai_key=None, gh=None, ai_budget=1500):
    """mode 'full': read YouTube, screen new uploads, publish. mode 'apply': only apply parent decisions
    from the review list and republish from the saved state (no YouTube calls)."""
    catalog_path = catalog_path or os.path.join(HERE, 'catalog.json')
    out_dir = out_dir or os.path.join(HERE, 'public')
    review_path = review_path or os.path.join(HERE, 'review.json')
    cat = json.load(open(catalog_path, encoding='utf-8'))
    state = review.load(review_path)
    first_run = not state['items']
    run_at = now_iso()
    review.apply_parent_decisions(state, gh)

    problems = state.get('problems', {})
    prev_problems = dict(problems)
    screen.USAGE.update({'in': 0, 'out': 0, 'calls': 0, 'failed': 0})
    shows_checked = 0
    if mode == 'full' and key:
        problems = {}
        budget = {'left': ai_budget}
        for show in cat['shows']:
            if not show.get('yt'):
                continue
            shows_checked += 1
            try:
                eps = episodes_for(key, show['yt'])
            except Exception as e:
                problems[show['id']] = str(e)[:200]
                continue
            if not eps:
                problems[show['id']] = 'no playable episodes found'
                continue
            new = []
            for n, ep in enumerate(eps):
                old = state['items'].get(ep['id'])
                rec = {k: ep.get(k) for k in FEED_FIELDS}
                rec.update(show=show['id'], n=n, seen=run_at)
                if old:
                    old.update(rec)
                    # hard rules apply every run, even to episodes approved earlier
                    if (ep.get('live') or ep.get('ageRestricted')) and old.get('by') != 'parent' and old.get('d') != 'block':
                        d, why = screen.rules(ep, 0)
                        old.update(d='block', by='rules', why=why, checked=run_at)
                    if old.get('by') == 'pending' or (ai_key and old.get('by') == 'rules' and old.get('d') == 'approve'):
                        new.append(ep)   # not checked yet, or only had the fixed checks before the AI key was added
                else:
                    rec.update(at=run_at, baseline=first_run)
                    state['items'][ep['id']] = rec
                    new.append(ep)
            if new:
                known = dict(show); known['_known_durs'] = [e.get('dur') for e in eps]
                for vid, dec in screen.screen(new, known, ai_key, budget).items():
                    state['items'][vid].update(dec, checked=run_at)
            time.sleep(0.05)
        state['lastFull'] = run_at
        state['problems'] = problems

    # publish: approved items seen in the latest full run, for shows still in the catalog
    live_shows = {s['id'] for s in cat['shows']}
    episodes = {}
    for vid, it in state['items'].items():
        if it.get('seen') == state.get('lastFull') and it.get('d') == 'approve' and it.get('show') in live_shows:
            episodes.setdefault(it['show'], []).append(it)
    for sid in episodes:
        episodes[sid] = [{k: x.get(k) for k in FEED_FIELDS} for x in sorted(episodes[sid], key=lambda x: x.get('n', 0))]
    blocked = sorted(v for v, it in state['items'].items() if it.get('d') in ('block', 'hold'))
    feed = {
        'feedVersion': 1,
        'generated': state.get('lastFull') or run_at,
        'published': run_at,
        # always newer than the last publish, so catalog edits (including removals) reach every app
        'catalogVersion': '%s.%s' % (cat['catalogVersion'], re.sub(r'\D', '', run_at)),
        'catalog': cat['shows'],
        'episodes': episodes,
        'blocked': blocked,
        'problems': problems,
        'supportEmail': cat.get('supportEmail', ''),
    }
    names = {x['id']: x['t'] for x in cat['shows']}
    review.sync_issue(state, gh, names)
    if mode == 'full' and key:
        new = [it for it in state['items'].values() if it.get('at') == run_at and not it.get('baseline')]
        spikes = {}
        for it in new:
            if it.get('d') in ('hold', 'block') and it.get('by') != 'pending':
                spikes[it['show']] = spikes.get(it['show'], 0) + 1
        spike_at = int(os.environ.get('LD_SPIKE', '5'))
        run = {
            'at': run_at,
            'new_live': sum(1 for it in new if it.get('d') == 'approve'),
            'new_held': sum(1 for it in state['items'].values() if it.get('checked') == run_at and it.get('d') == 'hold' and it.get('by') != 'pending'),
            'new_blocked': sum(1 for it in new if it.get('d') == 'block'),
            'cost': round(screen.usage_cost(), 4),
        }
        state.setdefault('runs', []).append(run)
        state['runs'] = state['runs'][-60:]
        facts = dict(run, spikes={k: v for k, v in spikes.items() if v >= spike_at}, problems=problems,
                     shows_checked=shows_checked, ai_failed=screen.USAGE['failed'],
                     ai_missing=not ai_key and weekly_day(),
                     cost_alert=float(os.environ.get('LD_COST_ALERT', '1.0')),
                     pending=sum(1 for it in state['items'].values() if it.get('by') == 'pending' and it.get('seen') == run_at),
                     live=sum(len(v) for v in episodes.values()), live_shows=len(episodes),
                     held_total=sum(1 for it in state['items'].values() if it.get('d') == 'hold' and it.get('by') != 'pending' and it.get('seen') == run_at))
        review.notify(state, gh, facts, names, prev_problems, weekly_day())
    review.save(state, review_path)
    os.makedirs(out_dir, exist_ok=True)
    # Static pages kept in the repository (privacy policy, etc.) are published next to the feed.
    site = os.path.join(HERE, 'site')
    if os.path.isdir(site):
        import shutil
        for name in os.listdir(site):
            if not name.startswith('.'):
                shutil.copy(os.path.join(site, name), os.path.join(out_dir, name))
    with open(os.path.join(out_dir, 'feed.json'), 'w', encoding='utf-8') as f:
        json.dump(feed, f, ensure_ascii=False, separators=(',', ':'))
    with open(os.path.join(out_dir, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(review.page(state, cat, feed, gh))
    held = sum(1 for it in state['items'].values() if it.get('d') == 'hold')
    print('feed.json: %d shows, %d live episodes, %d waiting for a parent, %d blocked, %d problems' % (
        len(episodes), sum(len(v) for v in episodes.values()), held,
        sum(1 for it in state['items'].values() if it.get('d') == 'block'), len(problems)))
    for k, v in problems.items():
        print('  problem:', k, '-', v)
    return feed


if __name__ == '__main__':
    mode = 'apply' if os.environ.get('GITHUB_EVENT_NAME') == 'issues' else 'full'
    key = os.environ.get('YT_API_KEY', '').strip()
    if mode == 'full' and not key:
        sys.exit('Set YT_API_KEY (a Google API key with YouTube Data API v3 enabled).')
    ai_key = os.environ.get('ANTHROPIC_API_KEY', '').strip() or None
    if mode == 'full' and not ai_key:
        print('No ANTHROPIC_API_KEY: new uploads get the fixed checks only.')
    gh = review.github_from_env()
    main(key, mode=mode, ai_key=ai_key, gh=gh)
