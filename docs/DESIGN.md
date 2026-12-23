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
6. **One accent.** `--ink` marks actions and the current place. Green is money in. Amber and red are for problems only, always with words.
7. **Everything can be undone or corrected**, and an answer shows its result straight away.
8. **Floor:** text contrast at least 4.5:1, visible keyboard focus, 40px controls, 16px inputs on phones, reduced motion respected.

## Where these came from
Ideas adapted from these guides (no code or text copied, nothing installed):
- [Anthropic frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design)
- [Vercel Web Interface Guidelines](https://github.com/vercel-labs/web-interface-guidelines)
- [Impeccable](https://github.com/pbakaus/impeccable): its simplify, layout, polish and critique guides
