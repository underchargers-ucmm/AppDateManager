# Browser workspace

A general browser inside ADM: real Google Chrome, shown in the Browser page, with one lasting profile per project. Code: `adm_web.py`, `adm_live.py`. Browser Lab and Web Lab stay as they are, for scripted tests.

**Status, 2026-12-25.** Not installed. Run on the owner's Mac in real Chrome: 11 of 11 live checks at 850432f, including pages from Supabase, GitHub, Vercel, Expo and Google Cloud (up to the sign-in page, nobody signed in), and 20 of 21 browser tests at 6c5776f. The one that failed starts the helper as a separate process, which needs a socket that ADM's approved terminal blocks. Chrome ran there without its own sandbox, inside ADM's.

**Changes wait for the owner.** After a hand-over, nothing in this list is sent until the owner allows it. After 3 minutes ADM blocks it.

| What | How ADM decides |
| --- | --- |
| Requests other than GET, HEAD and OPTIONS | Always, whatever the button is called |
| Live connections (WebSocket, WebTransport) | Always. The owner allows an address once, until control ends. ADM cannot hold single messages after that |
| Any load of an address with an action in it, such as `/orders/7/delete` or `?action=archive` | By its words, also after a redirect |
| A page address with a value ADM does not know, such as `?do=x` or `?token=...` | By its names |
| Every page load | Only with "Also before every page" |

Chrome itself refuses live connections, through a small extension that ADM loads into this profile and removes when the browser closes. Chrome brings some extensions of its own, so ADM knows its extension by its exact id. Service and shared workers are outside its reach, so ADM starts them without the means to connect. Pages with a live connection reload at the hand-over. If Chrome cannot load the extension, agents get no access in this mode.

**Limits.** A site that changes data when a plain address such as `/go/7` is loaded can only be stopped with "Also before every page", and not at all when a script loads that address in the background. WebRTC is not covered; it needs a server to set it up, and that request is.

## How it works

- ADM controls Chrome through a private pipe. There is no debugging port, so no other program can join a signed-in browser.
- Profiles are in ADM's data folder, readable only by your macOS user, and closed to agent terminals. Closing the browser keeps cookies.
- Only `http` and `https` pages open. Downloads go to the profile's own folder in `~/ADM Downloads`. A browser nobody uses or watches for 30 minutes closes.
- Tools: tabs, address bar, back, forward, reload, elements, console, network. Addresses are shown without their query, and known secrets are hidden. Both are best effort.

## Profiles

- Any number of named profiles, each with its own sign-ins, cookies, extensions and downloads. A project's earlier browser is its first profile, unchanged.
- A profile belongs to one project or is personal. The owner chooses which one a project uses, and who may use it: only the owner, Claude too, or every connected AI. Personal profiles are never open to an AI.
- ADM shows the GitHub and Supabase account a profile is signed in to. With an expected account set, ADM warns about another one, and AIs stop on that site.
- Extensions and Chrome's own developer tools: use **Sign in or open in Chrome**.
- An AI can upload only files from the project's folders or the profile's downloads. The owner can choose any file.
- The Supabase account is read from its dashboard page, so it is as recent as the last visit there.

## Signing in

**Sign in or open in Chrome** ends ADM's connection, takes control back from agents, and opens the same profile in an ordinary Chrome window. Passwords, second factors and CAPTCHAs happen there. **Done in Chrome** closes that window and returns to ADM with the session.

ADM does not hide that Chrome is controlled. A site may refuse to work inside ADM; use the ordinary window for that site.

## Agents

- They need the `control_browser` grant, which no upgrade gives, and a hand-over by the owner that names the sites and ends after four hours.
- They act with whatever the profile is signed in to. Name only the sites you want them to use.
- They stop on password and code fields, CAPTCHAs, card fields and known sign-in, token and payment pages.
- They cannot press a button called delete, pay, publish, deploy, authorize, reveal or similar. This is a help, not a boundary: a page can name a button anything, and other languages are not covered.
