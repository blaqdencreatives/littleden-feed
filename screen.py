"""Screening for new Little Den episodes: fixed rules first, then an AI check of title, description,
tags, length and thumbnail. The AI never sees the video itself (YouTube doesn't allow downloading it),
so anything uncertain is held for a parent to look at.

Decisions: 'approve' (goes live), 'hold' (waits for a parent), 'block' (never goes live).
"""
import json, os, re, urllib.request

RANK = {'approve': 0, 'hold': 1, 'block': 2}
AI_URL = 'https://api.anthropic.com/v1/messages'
AI_MODEL = os.environ.get('AI_MODEL', 'claude-haiku-5-5')
BATCH = 8
# Estimated price per million tokens (US$). Override with AI_PRICE_IN / AI_PRICE_OUT if Anthropic's prices differ.
PRICE_IN = float(os.environ.get('AI_PRICE_IN', '1.0'))
PRICE_OUT = float(os.environ.get('AI_PRICE_OUT', '5.0'))
USAGE = {'in': 0, 'out': 0, 'calls': 0, 'failed': 0}


def usage_cost():
    return USAGE['in'] / 1e6 * PRICE_IN + USAGE['out'] / 1e6 * PRICE_OUT

HOLD_WORDS = re.compile(
    r'compilation|marathon|\bfull season\b|\b\d+\s*(?:hours?|hrs?)\b|\b(?:1|one|two|2|3)\s*hour|\blive\b|livestream|'
    r'premiere|trailer|teaser|\bpromo\b|\btoys?\b|unboxing|challenge|#shorts|\bshorts\b|reaction|mashup|\bbest of\b|'
    r'\bgiveaway\b|\bmerch\b|\bsubscribe\b|\bprank\b|\bscary\b|\bhorror\b|halloween special', re.I)


def worse(a, b):
    return a if RANK[a] >= RANK[b] else b


def median(xs):
    xs = sorted(x for x in xs if x)
    return xs[len(xs) // 2] if xs else 0


def rules(item, typical):
    """Returns (decision, reason) from fixed checks."""
    if item.get('ageRestricted'):
        return 'block', 'YouTube marks it age-restricted'
    if item.get('live'):
        return 'block', 'a live stream or live-stream recording'
    if '\U0001F534' in item.get('title', ''):
        return 'hold', 'title has a red "live" dot'
    m = HOLD_WORDS.search(item.get('title', '') + ' ' + ' '.join(item.get('tags') or []))
    if m:
        return 'hold', 'title mentions "%s"' % m.group(0).strip()
    dur = item.get('dur') or 0
    if typical and dur > max(typical * 2.5, 30 * 60):
        return 'hold', 'much longer than usual (%d min), maybe a compilation' % (dur // 60)
    if item.get('madeForKids') is False:
        return 'hold', 'not marked as made for kids on YouTube'
    return 'approve', 'passed the fixed checks'


def http_post(url, headers, body):
    """Replaced in tests."""
    req = urllib.request.Request(url, data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode('utf-8'))


SYSTEM = """You screen YouTube uploads for Little Den, a calm video app for children aged 1 to 7.
Each upload comes from a show's official channel that a parent already approved. Decide, for each upload,
whether it is a normal episode (or episode-length segment) of that show in its usual calm, low-stimulation style.
An official read-along of the show's own books (the storybook pages shown while a narrator reads aloud) also
counts as a normal episode when it comes from this official channel and looks calm.

You cannot watch the video. Judge only from the title, description, tags, length compared with the show's
typical episode, YouTube's made-for-kids flag, notes from fixed checks, and the thumbnail image.

- "approve": clearly an ordinary episode of this show, calm, nothing odd.
- "hold": anything you are not sure about: compilations, very long videos, different shows or spin-offs,
  songs or extras that may be faster-paced, loud or busy thumbnails, clickbait wording, unclear content.
- "block": clearly not for young children, an advert or merch promotion, a live stream, a trailer,
  reaction or prank video, frightening content, or a high-stimulation style (fast cuts, flashing, shouting).

When unsure, choose "hold". Reply with only a JSON array, one object per upload, in the same order:
[{"id": "...", "decision": "approve|hold|block", "reason": "at most 15 words"}]"""


def _describe(i, it, show, typical, rule_note):
    return ('Upload %d\nid: %s\nshow: %s (%s)\ntitle: %s\ndescription: %s\ntags: %s\nlength: %d min (typical %s min)\n'
            'made for kids: %s\nfixed checks: %s\nthumbnail: image %d below' % (
                i + 1, it['id'], show.get('t', ''), show.get('n', ''), it.get('title', ''),
                (it.get('desc') or '')[:400].replace('\n', ' '), ', '.join((it.get('tags') or [])[:12]),
                (it.get('dur') or 0) // 60, (typical // 60) if typical else '?',
                {True: 'yes', False: 'no'}.get(it.get('madeForKids'), 'unknown'), rule_note, i + 1))


def ai_batch(key, batch, show, typical, notes, with_images=True):
    content = [{'type': 'text', 'text': '\n\n'.join(_describe(i, it, show, typical, notes[it['id']]) for i, it in enumerate(batch))}]
    if with_images:
        for i, it in enumerate(batch):
            if it.get('thumb'):
                content.append({'type': 'text', 'text': 'Image %d:' % (i + 1)})
                content.append({'type': 'image', 'source': {'type': 'url', 'url': it['thumb']}})
    res = http_post(AI_URL, {'x-api-key': key, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'},
                    {'model': AI_MODEL, 'max_tokens': 2000, 'system': SYSTEM, 'messages': [{'role': 'user', 'content': content}]})
    u = res.get('usage') or {}
    USAGE['in'] += int(u.get('input_tokens') or 0) + int(u.get('cache_read_input_tokens') or 0) + int(u.get('cache_creation_input_tokens') or 0)
    USAGE['out'] += int(u.get('output_tokens') or 0)
    USAGE['calls'] += 1
    text = ''.join(b.get('text', '') for b in res.get('content') or [] if b.get('type') == 'text')
    m = re.search(r'\[.*\]', text, re.S)
    out = {}
    for r in json.loads(m.group(0)) if m else []:
        d = str(r.get('decision', '')).lower()
        if r.get('id') and d in RANK:
            out[r['id']] = (d, str(r.get('reason', ''))[:160])
    return out


def screen(items, show, ai_key=None, budget=None):
    """items: new uploads of one show. Returns {id: {'d', 'by', 'why'}}.
    budget: dict {'left': n} shared across shows, limits AI calls per run."""
    typical = median([x.get('dur') for x in items] + (show.get('_known_durs') or []))
    out, notes, ask = {}, {}, []
    for it in items:
        d, why = rules(it, typical)
        out[it['id']] = {'d': d, 'by': 'rules', 'why': why}
        notes[it['id']] = why
        if d != 'block':
            ask.append(it)
    if not ai_key:
        return out
    for i in range(0, len(ask), BATCH):
        batch = ask[i:i + BATCH]
        if budget is not None:
            if budget['left'] < len(batch):
                for it in batch:
                    out[it['id']] = {'d': 'hold', 'by': 'pending', 'why': 'waiting for the AI check (next run)'}
                continue
            budget['left'] -= len(batch)
        try:
            try:
                got = ai_batch(ai_key, batch, show, typical, notes)
            except Exception:
                got = ai_batch(ai_key, batch, show, typical, notes, with_images=False)
        except Exception:
            got = {}
            USAGE['failed'] += 1
        for it in batch:
            if it['id'] in got:
                d, why = got[it['id']]
                rd = out[it['id']]['d']
                final = worse(d, rd)
                out[it['id']] = {'d': final, 'by': 'ai', 'why': why if final == d else notes[it['id']]}
            else:
                out[it['id']] = {'d': 'hold', 'by': 'pending', 'why': 'AI check failed, will retry next run'}
    return out
