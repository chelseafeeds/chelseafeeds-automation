# ChelseaFeeds Automation

Chelsea FC news collection, repeat checking, article writing, original illustrations and automatic Blogger publishing.

## Current pipeline

1. **Collect** (`collect_news.py`, `direct_source_discovery.py`, `publisher_sources.py`): checks 114 distinct publishers. 32 are read directly; 82 more are read through per-publisher search feeds, a third of them on each run. `x_source.py` adds Chelsea posts by Fabrizio Romano (@FabrizioRomano) as leads: each headline is searched on the web and matching publisher articles supply the detail. X charges per post read, so reads are capped at 40 a day (`X_SOURCE_DAILY_READS`). Photos attached to posts are not used.
2. **Skip repeats** (`story_dedupe.py`): compares each story with everything covered in the last 14 days (same source article, same or near-identical headline, same person and subject, same fixture guide) before any AI request is spent.
3. **Write** (`process_news.py`): reads the publisher pages and writes an attributed article with Groq. Minimum 1,000 words, target 1,200. Stories with too little source text wait instead of being padded. Claims are not independently fact-checked.
4. **Photo** (`commons_photos.py`, `generate_featured_images.py`): finds a real photo of the person in the story on Wikimedia Commons. It must score at least 85, allow commercial reuse and carry its credit. Otherwise a Stamford Bridge photo is used, then the logo. Photos from news publishers are not used.
5. **Publish** (`auto-schedule-editorial-batch.yml`): posts go live on Blogger automatically, two minutes apart, then are announced on X.

The photo score is a rule-based check: 50 for the right person, 20 for a Chelsea setting, 15 for the right period and 15 for picture quality.

Settings such as `MIN_ARTICLE_WORDS` are in `.github/workflows/process-news.yml`.

## Article generation (Groq)

The processor uses Groq's OpenAI-compatible API.

1. Create a Groq API key in the official console: https://console.groq.com/keys
2. In GitHub repository Settings → Secrets and variables → Actions, create `GROQ_API_KEY`.
3. Save the key only as a GitHub Actions secret. Never commit it or paste it into issues/chat.

Default model: `openai/gpt-oss-120b`. Model availability and rate limits can change.

## Editorial quality and publishing safeguards

- Source accessibility and publisher counts are evidence triage, not factual verification.
- Automated quality checks cover substantive article length, title and description fields, headings, source links, allowed source URLs and unsafe HTML.
- Direct quotations are not requested; unsupported claims should be omitted or flagged.
- Every article remains `draft_requires_editorial_review`; `claims_verified` remains false.
- A quality-passed article is not discarded if thumbnail creation fails; the image status is reported separately.


## Guarded Blogger publishing and optional X announcement

A separate **manual-only** workflow now exists at `.github/workflows/publish-reviewed-article.yml`. It does not run after collection and does not publish anything automatically.

### Required GitHub Actions secrets

In repository Settings → Secrets and variables → Actions, add:

**Blogger**
- `BLOGGER_CLIENT_ID` — Google OAuth client ID for a project with Blogger API v3 enabled.
- `BLOGGER_CLIENT_SECRET` — matching OAuth client secret.
- `BLOGGER_REFRESH_TOKEN` — OAuth refresh token authorized for the Blogger account that owns the blog.
- `BLOGGER_BLOG_ID` — numeric Blogger blog ID.

Never put these values in repository files, workflow inputs, issues, or chat. The workflow reads them only from GitHub Actions secrets.

### How to run it safely

1. Add the four Blogger secrets listed above. Enable Blogger API v3 in the matching Google Cloud project and authorize the OAuth client for the blog owner account.
2. No image service is needed: photos come from Wikimedia Commons.
3. Open Actions → **ChelseaFeeds Publish Reviewed Article** → Run workflow.
4. Enter the successful editorial processor run ID and the exact `event_id` from that run's `blogger_ready_posts.json`.
5. The workflow automatically uploads the selected featured image, validates its source metadata and creates or updates the matching Blogger draft. There are no public-publish or X-posting switches.
6. Inspect the Blogger draft, including image relevance, visible image credit or AI disclosure, formatting, labels and search description.

The publisher refuses records that do not match the expected review status and safety flags, checks required SEO fields and rejects unsafe HTML. It selects exactly one article by `event_id`, refuses ambiguous duplicate drafts and refuses to run in live-publishing mode.

**Important:** this is a controlled draft-testing tool, not unattended auto-publishing. Public publishing remains hard-disabled in the current publisher code.

## Workflow artifacts

Open Actions → ChelseaFeeds Evidence and Article Drafts → latest successful run → Artifacts. Download `chelseafeeds-editorial-results` to inspect `blogger_ready_posts.json`, `article_drafts.json`, the editorial report and generated images. The manual draft workflow uploads the selected image to the public ChelseaFeeds image repository and embeds it, together with its credit or AI disclosure, in the Blogger draft.


## Draft-only featured-image publishing test

The manual Blogger workflow now accepts only the source workflow run ID and exact article event ID. It has no public-publish or X-posting switches. The publisher itself also rejects a live-publishing request, and always creates or updates a Blogger draft. Check the Blogger draft and the image credit/disclosure before any future change to publication permissions.


## Free post-publication discovery and promotion

The separate `.github/workflows/free-discovery-promotion.yml` workflow runs after the Blogger scheduler completes on `main`. It also runs compile and offline safety tests on pull requests; PR checks do not contact external services or publish content.

The workflow:
- Reads the completed scheduler's GitHub Actions logs and extracts only structured Blogger/X status records.
- Checks each returned ChelseaFeeds permalink publicly. A post is treated as live only when the HTTPS page returns HTTP 200 and its canonical permalink and article markup are confirmed. Scheduled, draft, inaccessible or unconfirmed URLs are not promoted.
- Checks the public Blogger RSS feed and sitemap endpoints. Google has no general-purpose URL-ping endpoint; the workflow checks the submitted sitemap/feed and does not claim this is a Google indexing request. Search Console API inspection is not enabled until separately authorized credentials are configured.
- Sends IndexNow notifications only when `INDEXNOW_KEY` and `INDEXNOW_KEY_LOCATION` are configured and the key file is fetched successfully from the same exact hostname as the submitted article URLs. Without a verified key file, it sends nothing and reports the blocker.
- Sends one Ping-O-Matic XML-RPC update notification for newly RSS-visible articles, with a persistent per-URL idempotency record.
- Leaves X publication to the existing scheduler's Blogger-LIVE-gated publisher to prevent duplicate tweets. It records the X result visible in scheduler logs.
- Can publish to a Facebook Page only when `FACEBOOK_PAGE_ID` and `FACEBOOK_PAGE_ACCESS_TOKEN` are configured. Otherwise it generates share-ready Facebook and Reddit copy in the report; it does not automatically post to Reddit communities.
- Saves `promotion_history.json` to prevent repeat successful notifications and uploads `promotion_report.json` as the `chelseafeeds-discovery-promotion-report` artifact.

### Optional configuration

Add these only through GitHub repository Settings → Secrets and variables → Actions:
- Secret `GSC_SERVICE_ACCOUNT_JSON`: a Google service-account JSON authorized with read-only access to the verified Search Console property.
- Variable `GSC_SITE_URL`: the exact Search Console property identifier, for example `https://www.chelseafeeds.com/` if that is the verified property.
- Secret `INDEXNOW_KEY`: the generated IndexNow key.
- Variable `INDEXNOW_KEY_LOCATION`: the HTTPS URL of the key text file hosted on the exact ChelseaFeeds hostname (the workflow verifies its contents before submission).
- Secrets `FACEBOOK_PAGE_ID` and `FACEBOOK_PAGE_ACCESS_TOKEN`: optional credentials for an authorized Facebook Page.

No Blogger, X, AI-provider or existing publishing secrets are changed by this workflow. It does not modify collection, editorial, scheduling, freshness, evidence or article-quality gates. A successful notification means the receiving service accepted the request, not that the URL was indexed or received traffic.
