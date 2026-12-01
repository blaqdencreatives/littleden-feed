# Little Den weekly feed

Once a week this job reads `catalog.json`, collects episodes from each show's **approved official YouTube channel or playlist**, and publishes `feed.json`. Every Little Den app downloads that one file, so YouTube is called about 100 times a week in total, however many families install the app. Your API key stays here and never ships inside the app.

The feed also carries the catalog, so **editing `catalog.json` updates every installed app** without releasing a new version.

## One-time setup (about 15 minutes, free)

1. **API key for the feed.** In Google Cloud (your Quiet Den project) → APIs and services → Credentials → Create credentials → API key. Name it `Little Den feed`. API restrictions → restrict to **YouTube Data API v3** only. Application restrictions → **None** (it runs on GitHub, not in the app). Copy the key.
2. **GitHub.** Make a free account at github.com (use a Blaq Den email). Click **New repository** → name `littleden-feed` → Public → Create.
3. **Upload this folder.** On the new repository page → **Add file → Upload files** → drag in everything in this folder, including the hidden `.github` folder (on Mac, press Cmd+Shift+. in Finder to see it). Commit.
4. **Add the key as a secret.** Repository → Settings → Secrets and variables → Actions → **New repository secret** → Name `YT_API_KEY`, Secret = the key → Add.
5. **Turn on Pages.** Settings → Pages → Build and deployment → Source: **GitHub Actions**.
6. **First run.** Actions tab → "Little Den weekly feed" → **Run workflow**. After about 2 minutes, your feed is at:
   `https://YOUR-GITHUB-NAME.github.io/littleden-feed/feed.json`
7. Send that address to Claude (or put it in `quietden/assets/www/config.js` as `feedUrl`) and rebuild the app.

After that it runs every day at 10:17 Manila time, and immediately whenever you edit `catalog.json`.

## Episode checks (added in Little Den 2.2)
Every new upload is checked before it reaches any app:
1. **Fixed checks**: age-restricted videos are blocked; titles like *compilation, live, trailer, toys, challenge*, unusually long videos, and videos not marked *made for kids* are held.
2. **AI check** (needs the `ANTHROPIC_API_KEY` secret): reads the title, description, tags, length and thumbnail and decides approve / hold / block, with a one-line reason. It can't watch the video, so anything uncertain is held.
3. **You**: held episodes appear on the GitHub issue **Little Den review list**. Tick *Approve* or *Block* and save; apps get the change within about an hour. The same issue lists episodes that went live in the last 14 days, each with a *Block* box for an emergency pull.

**Notifications.** After each daily run the feed posts a comment on the review list, @mentioning you, when anything needs attention: new held episodes, a channel suddenly producing many held or blocked uploads, a show failing (new or 2 runs in a row), the AI check failing, or the AI cost of a run going over `LD_COST_ALERT` (US$1 by default). Every Monday it also posts a weekly summary. GitHub sends these by email and to the GitHub phone app.

Decisions are saved in `review.json` (the workflow commits it). Don't edit it by hand.
The status page `https://YOUR-GITHUB-NAME.github.io/littleden-feed/` shows live, held and blocked counts.

## Monthly check (30 to 60 minutes)
- Watch a few minutes of 2 or 3 recent episodes per show: the AI can't judge pacing inside a video.
- Open `https://YOUR-GITHUB-NAME.github.io/littleden-feed/` to see how many shows have episodes and which had problems.
- For any problem show, check its channel on YouTube; swap a whole channel (`{"h": "@Handle"}`) for a hand-picked playlist (`{"p": "PL..."}`) when a channel starts mixing in non-calm videos.
- Add a show: copy an entry in `catalog.json`, give it a new `id`, title, ages, a one-line calm note, and its official source. Bump `catalogVersion` (e.g. `2026.12.15`) so apps pick it up.

## Rules this follows
- Reads only the channels and playlists listed in the catalog; never searches YouTube.
- Keeps only public, embeddable videos of 4 minutes or longer.
- Apps ignore episode data older than 30 days (YouTube's data-storage rule), and the feed refreshes weekly.
