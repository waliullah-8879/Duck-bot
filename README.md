# Bird Daily Video Bot

Makes one 30-40 second vertical Urdu documentary per run about one of the 45 migratory bird species in the rotation, then posts it to your Facebook Page.

**Pipeline:** pick one species → collect exact-species Pixabay clips → write that species' documentary script (Claude or Urdu fallback) → voiceover (edge-tts, free) → assemble with ffmpeg (1080x1920, no on-video captions) → upload to Facebook Page. If stock footage is sparse, available exact-match clips are reused to fill the video; unrelated species are never substituted. Cartoons, 3D animations, toys, and pet footage are filtered out. Scheduled runs skip up to ten species if no exact tagged footage is available.

## 1. Setup (local test)

```bash
sudo apt install ffmpeg        # or: brew install ffmpeg / choco install ffmpeg
pip install -r requirements.txt
cp .env.example .env           # then fill in the keys
python main.py --dry-run       # builds output/<title>.mp4, does NOT post
```

## 2. Keys you need

| Key | Where | Cost |
|---|---|---|
| `PIXABAY_API_KEY` | https://pixabay.com/api/ | Free |
| `FB_PAGE_ID`, `FB_PAGE_TOKEN` | Meta for Developers (below) | Free |
| `ANTHROPIC_API_KEY` (optional) | https://console.anthropic.com | Pay per use, very small (up to two short calls a day) |

### Facebook Page token
1. Go to https://developers.facebook.com → create an app (type: Business).
2. Add the Pages API. In Graph API Explorer, request permissions `pages_show_list`, `pages_manage_posts`, `pages_read_engagement` (and `publish_video` if offered).
3. Generate a User token, exchange it for a long-lived one, then call `GET /me/accounts` to get the **Page access token** and **Page ID**.
4. Use a Page token from a long-lived user token so it does not expire in an hour. You must be an admin of the Page.
5. Your app may need Meta App Review before it can post to a Page that is not your own test Page. In Development mode it works for Pages you administer.

## 3. Run it every day (free)

1. Push this folder to a **private** GitHub repo.
2. Repo → Settings → Secrets and variables → Actions → add `PIXABAY_API_KEY`, `FB_PAGE_ID`, `FB_PAGE_TOKEN`, `ANTHROPIC_API_KEY`.
3. The workflow in `.github/workflows/daily.yml` publishes two videos per day, about 12 hours apart:
   - **01:00 UTC:** US evening (8 PM Eastern / 5 PM Pacific during standard time; one hour later during daylight saving time).
   - **13:00 UTC:** Asian evening (6 PM Pakistan, 6:30 PM India, 7 PM Bangladesh).
   GitHub Actions cron times are UTC and may start a little later during high platform load. You can also trigger a run manually from the Actions tab.

## 4. Customize
- **Topics:** edit `topics.py`. Rotation covers the 45 species in five groups, uses scientific names in footage search and matching, and avoids repeating a species until the full topic pool has cycled.
- **Voice:** the default is Pakistani Urdu (`ur-PK-AsadNeural`). Set `TTS_VOICE` to another Urdu voice if preferred (run `edge-tts --list-voices`).
- **Length / style:** edit the documentary prompt in `script_gen.py`. Adding `ANTHROPIC_API_KEY` enables longer, species-focused scripts; without it, the bot uses a general Urdu bird-documentary fallback.

## Things to know
- **Language and footage:** narration and footage stay focused on one species. If Pixabay has only one exact-tagged clip, it may be reused to fill the video rather than blocking the upload or substituting unrelated footage. The video itself has no burned-in voiceover captions.
- **Image check:** the reference images are multi-species charts, so the visual similarity check is advisory; Pixabay footage must still pass exact-species tag matching.
- **Footage source:** Pixabay search responses are cached for 24 hours as required by its API terms. Requests are paced to avoid rate limits and HTTP 429 responses are retried; if the API quota is exhausted, wait for it to reset before rerunning. The post description credits Pixabay.
- **Repetitive content:** Facebook can reduce reach for fully automated, low-effort pages. Review the first videos, add your own clips/photos, and keep the facts accurate.
- **Reels:** this uses the standard video endpoint. Facebook Reels use a separate multi-step upload API if you want to switch later.
