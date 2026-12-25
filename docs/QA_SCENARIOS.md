# QA scenarios

**Status, 2026-12-25.** Not installed. Run on the owner's Mac in real Chrome, on a new iPhone simulator and on new Android emulators: recording, replay from a closed app, checks, and a failing run with its evidence.

Record what you or an agent does in the live browser or on an assigned device, replay it, and keep what the replay saw.

- **Record:** open the browser or show a device screen, open "QA scenarios", name it and use the screen. ADM stores each step by the name and kind of the element, not by its position. Where nothing has a name, it stores the place relative to the screen.
- **Check:** a text that must show, a text that must not show, or a part of the address. ADM refuses a check that is not true while you record.
- **Replay:** each element or text gets 10 seconds to appear. The replay uses the same way in as an agent, so the hand-over, held changes and private pages apply unchanged. It waits up to 5 minutes when you have to sign in or decide about a change.
- **Evidence:** a picture at every check and at the end. A failure adds a picture, the text on the screen, the failed step, and the console and requests, or the app's logs. ADM keeps the newest 20 runs per project.
- **Agents:** the tool is `qa_scenarios`. They need the same grant and hand-over as for the browser or the device, also to read evidence. Only the owner deletes a scenario.

**Never stored:** anything on sign-in pages, password fields or CAPTCHAs, and typed text that looks like a secret. The scenario gets a step for you instead. Other text you type is stored, so use test data.

**Limits.** A recording is lost if ADM closes before you save it. Reading the screen makes each recorded tap on Android a second or two slower. Fields without an id are found by their current text. A scenario for one device runs on another one only of the same platform.

Files are in `scenarios/<project>` in ADM's data folder. Code: `worker/adm_scenarios.py`, `src/scenarios.tsx`.
