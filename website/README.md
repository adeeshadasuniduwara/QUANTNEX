# QUANTNEX Public Website

A lightweight, responsive static landing website for QUANTNEX.

## Preview locally

Open `index.html` in a modern browser, or serve this folder with any static file server.

## Live Sri Lanka clock

The clock uses the IANA timezone `Asia/Colombo` with the browser's `Intl.DateTimeFormat` API. It does not rely on the visitor's device timezone.

## Security notes

- No third-party JavaScript, trackers, external fonts or analytics.
- A restrictive Content Security Policy is included in the HTML. CSS and JavaScript are served from local files and inline scripts/styles are not required.
- `_headers` adds security response headers on hosts that support the Cloudflare Pages / Netlify headers-file convention.
- All external links use `rel="noopener noreferrer"`.
- No secrets, API keys or private configuration belong in this static site.
- Static HTML cannot provide server-side authentication, database security or protect secrets. Those require a separately secured backend.

## Deployment

The GitHub Actions workflow in `.github/workflows/deploy-website.yml` publishes this folder to GitHub Pages. In repository Settings → Pages, select **GitHub Actions** as the build and deployment source if Pages is not already enabled.

Expected GitHub Pages URL:
`https://adeeshadasuniduwara.github.io/QUANTNEX/`

The website links to the official GitHub Releases page. It does not claim an installer is available until a real release is published.
