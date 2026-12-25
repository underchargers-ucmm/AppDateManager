# Browser workspace

A general browser inside ADM: real Google Chrome, shown in the Browser page, with one lasting profile per project. Code: `adm_web.py`, `adm_live.py`. Browser Lab and Web Lab stay as they are, for scripted tests.

**Status, 2026-12-25.** Not installed. Run on the owner's Mac in real Chrome: 11 of 11 live checks at 850432f, including pages from Supabase, GitHub, Vercel, Expo and Google Cloud (up to the sign-in page, nobody signed in), and 20 of 21 browser tests at 6c5776f. The one that failed starts the helper as a separate process, which needs a socket that ADM's approved terminal blocks. Chrome ran there without its own sandbox, inside ADM's.

**Changes wait for the owner.** After a hand-over, ADM holds requests that can change something (anything except GET, HEAD and OPTIONS), whatever the button is called, for up to 3 minutes. The owner can allow changes when handing over. Not held: WebSocket messages, and sites that change data through a GET request.

## How it works

- ADM controls Chrome through a private pipe. There is no debugging port, so no other program can join a signed-in browser.
- Profiles are in ADM's data folder, readable only by your macOS user, and closed to agent terminals. Closing the browser keeps cookies.
- Only `http` and `https` pages open. Downloads are off. A browser nobody uses or watches for 30 minutes closes.
- Tools: tabs, address bar, back, forward, reload, elements, console, network. Addresses are shown without their query, and known secrets are hidden. Both are best effort.

## Signing in

**Sign in to a site** ends ADM's connection, takes control back from agents, and opens the same profile in an ordinary Chrome window. Passwords, second factors and CAPTCHAs happen there. **Done signing in** closes that window and returns to ADM with the session.

ADM does not hide that Chrome is controlled. A site may refuse to work inside ADM; use the ordinary window for that site.

## Agents

- They need the `control_browser` grant, which no upgrade gives, and a hand-over by the owner that names the sites and ends after four hours.
- They act with whatever the profile is signed in to. Name only the sites you want them to use.
- They stop on password and code fields, CAPTCHAs, card fields and known sign-in, token and payment pages.
- They cannot press a button called delete, pay, publish, deploy, authorize, reveal or similar. This is a help, not a boundary: a page can name a button anything, and other languages are not covered.
