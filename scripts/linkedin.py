#!/usr/bin/env python3
"""
Share a new blog post on the Tohtally LinkedIn company page.

If LINKEDIN_TOKEN and LINKEDIN_ORG_ID are set (a LinkedIn app with the Community Management API,
and you an admin of the page), it posts the article with its photo. Otherwise it opens a GitHub
issue with the post written out, so you can paste it yourself (GitHub emails you when it's opened).
"""
import datetime as dt
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = "https://tohtally.com"


def call(url, data=None, headers=None, method=None, raw=None):
    h = {"User-Agent": "TohtallyBlogBot/1.0"}
    h.update(headers or {})
    body = raw if raw is not None else (json.dumps(data).encode() if data is not None else None)
    if data is not None and raw is None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.headers, r.read()


def linkedin(post, text, url):
    tok, org = os.environ["LINKEDIN_TOKEN"], os.environ["LINKEDIN_ORG_ID"].replace("urn:li:organization:", "")
    # LinkedIn API versions are YYYYMM and each lasts about a year: use the one from two months ago
    d = dt.date.today().replace(day=1) - dt.timedelta(days=40)
    ver = os.environ.get("LINKEDIN_VERSION") or f"{d:%Y%m}"
    H = {"Authorization": f"Bearer {tok}", "LinkedIn-Version": ver, "X-Restli-Protocol-Version": "2.0.0"}
    owner = f"urn:li:organization:{org}"
    thumb = None
    try:   # upload the cover photo as the link's thumbnail
        _, _, b = call("https://api.linkedin.com/rest/images?action=initializeUpload", {"initializeUploadRequest": {"owner": owner}}, H, "POST")
        v = json.loads(b)["value"]
        img = (ROOT / "images" / post["image"]["file"]).read_bytes()
        call(v["uploadUrl"], headers={"Authorization": f"Bearer {tok}", "Content-Type": "image/jpeg"}, method="PUT", raw=img)
        thumb = v["image"]
    except Exception as e:
        print("thumbnail upload failed, posting without it:", e)
    article = {"source": url, "title": post["title"], "description": post["excerpt"][:250]}
    if thumb:
        article["thumbnail"] = thumb
    payload = {"author": owner, "commentary": text, "visibility": "PUBLIC",
               "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
               "content": {"article": article}, "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False}
    st, hd, _ = call("https://api.linkedin.com/rest/posts", payload, H, "POST")
    print("LinkedIn post created:", st, hd.get("x-restli-id"))


def issue(post, text, url):
    repo, tok = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not (repo and tok):
        print(text); return
    body = (f"A new post is live: {url}\n\nLinkedIn isn't connected yet, so here's the post for the Tohtally page. "
            f"Copy it, paste it as a new post on the page, and close this issue.\n\n---\n\n{text}\n\n---\n"
            f"Photo for the post: https://raw.githubusercontent.com/{repo}/main/images/{post['image']['file']}")
    call(f"https://api.github.com/repos/{repo}/issues",
         {"title": f"LinkedIn: {post['title']}", "body": body},
         {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}, "POST")
    print("opened an issue with the LinkedIn post")


def main():
    slug = sys.argv[1] if len(sys.argv) > 1 else json.loads((ROOT / "posts" / "index.json").read_text())[0]["slug"]
    post = json.loads((ROOT / "posts" / f"{slug}.json").read_text())
    url = f"{SITE}/blog?p={slug}"
    text = (post.get("linkedin") or post["excerpt"]).replace("{LINK}", url)
    if url not in text:
        text = text.rstrip() + "\n\n" + url
    if os.environ.get("LINKEDIN_TOKEN") and os.environ.get("LINKEDIN_ORG_ID"):
        try:
            linkedin(post, text, url); return
        except Exception as e:
            print("LinkedIn post failed, falling back to an issue:", e)
    issue(post, text, url)


if __name__ == "__main__":
    main()
