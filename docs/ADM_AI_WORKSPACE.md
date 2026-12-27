# AI Workspace

One chat for each project. Claude's questions, the answers of ChatGPT and of the owner, and approvals are in it, oldest first. Trusted Agent Mode is one switch above the chats.

## How a question is answered

1. Claude calls `ask_ai_supervisor` (kind `development` or one of the `qa_` kinds) with the question, sanitized evidence and, when there are choices, `options`.
2. The owner's own answer to the same question with the same options, from the last 30 days, is returned at once as `reused`. Questions under 30 characters and owner-only questions are always asked again. The exact same question within 24 hours returns its first receipt.
3. Owner-only questions (production, live databases, money, credentials, releases, pushes to main, or `requires_owner`) wait for the owner in the chat. ADM never sends them by itself, and ChatGPT cannot answer them.
4. Everything else goes to the ChatGPT conversation of the project. When "ChatGPT answers" is on and the caller may send, ADM types it there itself, one question after the other. It opens the conversation once when it is closed and waits while ChatGPT writes.
5. ChatGPT calls `answer_claude(code, answer)`, or `ask_owner=true` when only the owner can decide. The code stands for the exact request and its content.
6. Claude reads the answer with `get_ai_supervisor(request_id, wait_seconds)`.

An answer is a recommendation. It approves nothing: every approval of ADM and of the services stays as it is. The owner can answer any open question himself.

## Setup, once per project

AI Workspace, Setup: paste the address of the ChatGPT conversation, choose the Chrome profile that is signed in to it, and turn ChatGPT answers on. This saves the conversation and adds `ask_ai_supervisor`, `read_ai_supervisor`, `send_ai_chat_prompt` and `submit_ai_decision` for this project to every connection that already has access to it. Nothing else changes. ChatGPT must be connected to ADM. Several projects can share one conversation, after a confirmation.

**Test the connection** checks the settings, the open tab and the grants. It sends nothing and cannot prove that ChatGPT will answer, so finish with one harmless question from Claude.

## Limits

- 12 questions a day for each project unless the owner changes it, and 15 minutes for an answer.
- ADM types only into the exact conversation. It refuses a missing or duplicate tab, an existing draft or attachment, and a changed address. It never sends an uncertain message twice, and reads nothing from the conversation.
- Do not commit private conversation addresses.
