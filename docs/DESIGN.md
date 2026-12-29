# Design rules

Ledger is a tool people open for a minute. Each page answers one question, and everything else waits until asked for.

| Page | The question it answers |
|---|---|
| Home | Am I spending more than usual? |
| Review | What was this payment? |
| Transactions | Where is that payment? |
| Insights | Where does my money go over time? |
| People | Who owes whom? |

## Rules
1. **One main thing per page.** One large number or one list leads. Other detail goes in a closed section (`More`) or the payment panel (`TxnDrawer`).
2. **Five main places.** New pages go in the quiet second list (`MORE` in `components/Nav.tsx`), not the main one.
3. **Lists, not wide tables.** Nothing may scroll sideways at 375px. A real table goes inside `.scroll`, in a closed section.
4. **Plain words.** Say what it means to the person ("Not spending"), not how it is stored ("own_transfer").
5. **Compare like with like.** A month in progress is compared with last month up to the same day (`pace` in `intelligence/analytics.py`).
6. **Two colours with jobs.** Leaf green (`--ink`) marks actions and the current place. Marigold (`--coin`) belongs to Anna: her, what she suggests, and what waits for an answer. Money in is the lighter green with a plus sign. Red is for problems only, always with words.
7. **Everything can be undone or corrected**, and an answer shows its result straight away.
8. **Floor:** text contrast at least 4.5:1, visible keyboard focus, 40px controls, 16px inputs on phones, reduced motion respected.

## Look
- **Anna** (`components/Anna.tsx`) is the mascot: a coin with the wavy edge of India's old one-anna piece. She appears where the app speaks to you: asking in Review, reacting on Home, answering questions, loading, and empty pages. Never as decoration beside a list, and at most one large Anna on a page.
- She has twelve moods (`Mood`). Pages set one that matches what happened: proud when the queue is cleared, confused when she didn't follow a question, worried when something failed. Wink, love and dizzy are only for play.
- She looks at the pointer, smiles when it reaches her, and reacts to taps. One listener serves every Anna; it is off under reduced motion, and never needed to use the app.
- Anna may only suggest questions she can answer: `backend/tests/test_assistant.py` asks every one on the page. She says when Ledger has no records for a period, and never answers a topic she doesn't know with a total.
- Her face follows the facts. Home uses the same comparison as the sentence beside her (`mood` in `app/page.tsx`).
- **Type** is Anek Latin, by the Indian type foundry Ek Type, served from our own site because the security rules block outside fonts. Amounts are the biggest thing on a page.
- **One dark panel** (`--panel`), used for Home's main number and the sign-in page only.
- Light and dark follow the device. Every colour is a variable at the top of `globals.css`; pages never name a colour themselves.

## Where these came from
Ideas adapted from these guides (no code or text copied, nothing installed):
- [Anthropic frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design)
- [Vercel Web Interface Guidelines](https://github.com/vercel-labs/web-interface-guidelines)
- [Impeccable](https://github.com/pbakaus/impeccable): its simplify, layout, polish and critique guides
