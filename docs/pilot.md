# Pilot guide for lens designers

Thank you for trying codev-mcp, which lets Claude work in your own CODE V. We
want to know where it helps with a real lens, and where it gets in the way.
Please use a lens you know well, so you can tell when an answer is wrong.

You need about five short sittings, one per task. Stop wherever you like: a
task you gave up on tells us as much as one that worked.

## Before you start

1. **Check that you may use this lens.** Lens data, plots and results go to
   Claude as part of your conversation, under your or your company's agreement
   with Anthropic. If the design is confidential, ask first, or use one that
   is not.
2. **Check your CODE V licence terms.** codev-mcp is unofficial: Keysight has
   not endorsed it. Your agreement may restrict using CODE V with third-party
   software or AI. If you are unsure, ask whoever manages your licence.
3. **Work on a copy of the lens file.**
4. **Install codev-mcp** as the [README](../README.md#install) describes, version
   0.6.0 or later. Then ask Claude to "run diagnose" and to "start a CODE V
   session". Each session takes a licence seat while it runs. A global search
   takes a second one.

If installing takes you more than 15 minutes, please stop and tell us where you
got stuck. That is a result too.

## The five tasks

Use your own words. The quoted lines only show the kind of thing to ask.

**1. Review.** Open your lens and ask for a design review.
> "Review this design. What limits it, and what would you try next?"

*Look for:* a wrong number, a wrong conclusion, or something obvious it missed.

**2. Requirements.** Give it your real requirements, then change something.
> "It must have EFL 50 ± 0.5 mm, MTF of at least 0.3 at 50 lp/mm at every
> field, and distortion under 1%. Does it pass, and by how much?"

*Look for:* requirements you could not express, and verdicts you disagree with.

**3. Improve it.** Ask for a better version within your limits.
> "Optimize it without making it longer, keep every edge above 1 mm, and compare
> it with what we started from."

*Look for:* whether you would keep the result, and how often you had to correct it.

**4. Build it.** Ask whether it can be made, and how it will perform.
> "Can this be made? Tolerance it, tell me the three worst tolerances, and
> predict the yield."

*Look for:* tolerances or shop limits that are unrealistic for your suppliers.

**5. Your own job.** Something you had to do this week anyway, start to finish.

*Look for:* the moment you went back to CODE V yourself, and why.

## Feedback form

Copy this and fill in what you can. Short answers are fine.

```text
Your work (e.g. camera lenses, infrared, microscopes):
CODE V version:                    Claude Desktop or Claude Code:
The kind of lens (no confidential details needed):

Installing: minutes taken, and anything that went wrong:

For each task (1 to 5):
  Finished / gave up / skipped:
  Right, partly right or wrong:
  Compared with doing it yourself: faster / same / slower
  Where you had to step in, or type CODE V commands yourself:

The most useful thing it did:
The most wrong or worrying thing it did:
What was missing that would make you use it every week:
Would you use it on your next project? yes / no / only if ...
```

Send it to the person who invited you. [GitHub issues](https://github.com/br24563/CodeV-mcp/issues)
are public, so do not put lens data or company names there.

If something breaks, ask Claude to "export a support bundle". It makes a zip
file on your computer and sends nothing. It holds no lens files or plots, but
its log lists the commands that were run, which can include lens values and
file paths. Look through it before you share it.
