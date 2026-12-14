# Tohtally blog

This repo writes the Tohtally blog (tohtally.com/blog). Once a week, at a random daytime hour,
GitHub Actions asks Google Gemini to write a post, finds a freely licensed photo from public sources,
and saves both here. tohtally.com reads the posts from this repo. Nothing runs on your server, and
it costs nothing (a public repo gets free Actions minutes; Gemini's free tier covers one post a week).

- `config/style.md`: how posts must read (your Perspectives voice, banned AI-sounding words, no dashes)
- `config/facts.md`: what Tohtally does and doesn't do. The writer can only claim what's in here.
- `config/topics.json`: the topic list it rotates through. Add or edit topics any time.
- `posts/`: the posts (JSON). `images/`: the cover photos.

## Set-up (about 10 minutes, all in the browser)

### 1. Create the repo
1. On github.com, click **+** (top right) > **New repository**.
2. Name it **tohtally-blog**, owner **nettlerick**, choose **Public**, tick nothing else, click **Create repository**.
   (If you use a different name, set it on tohtally.com: Admin setting `blog_repo`, e.g. `nettlerick/my-blog`.)
3. On the empty repo page, click **uploading an existing file**.
4. Unzip `tohtally-blog-repo.zip` on your computer, open the folder, select everything inside it
   (including the `.github` folder; on a Mac press Cmd+Shift+. in Finder to see it) and drag it all into the page.
5. Click **Commit changes**.
6. Check the repo now shows a `.github` folder. If it doesn't (some browsers skip hidden folders):
   click **Add file** > **Create new file**, type the name `.github/workflows/tohtally-blog.yml`,
   paste in the contents of that file from the zip, and click **Commit changes**.

### 2. Get a free Gemini key
1. Go to **aistudio.google.com**, sign in with your Google account.
2. Click **Get API key** > **Create API key** (create it in a new project if asked). Copy the key.
   Don't add billing: the free tier is enough.

### 3. Give the key to the repo (you paste it, nobody else sees it)
1. In the repo: **Settings** > **Secrets and variables** > **Actions** > **New repository secret**.
2. Name: `GEMINI_API_KEY`, Secret: paste the key, **Add secret**.

### 4. Let Actions save posts
**Settings** > **Actions** > **General** > *Workflow permissions* > choose **Read and write permissions** > **Save**.

### 5. Write the first post now
**Actions** tab > **Tohtally blog** (left) > **Run workflow** > **Run workflow**.
After about two minutes the post is in `posts/`, and it's live on tohtally.com/blog within 15 minutes.
You can type a topic in the box before running it to choose what it writes about.

From then on it posts once a week by itself, at a random time between 07:00 and 22:00.

## LinkedIn (Tohtally company page)

Until LinkedIn is connected, each new post opens an **issue** in this repo called "LinkedIn: …" with the
post written out and the photo link. GitHub emails you; copy it onto the Tohtally page and close the issue.

To post automatically instead:
1. Go to **linkedin.com/developers** > **Create app**. Link it to the Tohtally company page
   (you must be an admin of the page) and verify the app from the page when LinkedIn asks.
2. In the app, **Products** > request **Community Management API**. LinkedIn reviews this; it can take a while,
   and they may ask what the app is for ("publishing our own blog posts to our own company page").
3. Once approved: **Auth** tab > add the scope `w_organization_social`, then use LinkedIn's **OAuth token tool**
   (Auth tab > "OAuth 2.0 tools") to create an access token for your account with that scope.
4. Add two repo secrets (as in step 3 above):
   - `LINKEDIN_TOKEN`: the access token
   - `LINKEDIN_ORG_ID`: the number in the Tohtally page's admin URL (linkedin.com/company/**12345678**/admin)
5. LinkedIn tokens last about 60 days. When one expires, the workflow falls back to the issue again, so
   nothing is lost; make a new token and replace the secret.

## Photos

Photos come from **Openverse** and **Wikimedia Commons** (free, openly licensed, no key needed), cropped to
16:9 and credited on the post with the photographer, licence and source, the same way your Perspectives covers
are credited. A post is only published once its photo is saved; if none is found, it tries again next run.
Optional: if you have a **Pexels** or **Unsplash** key, add it as a secret (`PEXELS_API_KEY` or
`UNSPLASH_ACCESS_KEY`) and those are tried first.

## Keeping it human

Every draft is checked before it's published: no em or en dashes, none of the words in `config/style.md`'s
"Never use" list, no bullet lists, one question at most, 450 to 750 words, Tohtally mentioned sparingly. If a
draft fails, Gemini is asked to fix exactly those things; anything still left is cleaned up automatically.
Sources are only kept if the link actually opens. Edit `config/style.md` to tune the voice.

## Changing things

- **A different Gemini model:** Settings > Secrets and variables > Actions > **Variables** > `GEMINI_MODEL`
  (e.g. `gemini-2.5-flash`). Otherwise it picks the newest stable Flash model automatically.
- **Pause the blog:** Actions tab > Tohtally blog > **⋯** > **Disable workflow**.
- **Remove a post:** delete its file in `posts/` and its entry in `posts/index.json`.
