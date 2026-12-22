# Equal Footing

**Pay what you're built on.**

A buyer pays the app. The library under it, the small tool under that, and the volunteer holding up both get nothing.
The market is working. The question is who it works for.

Equal Footing works out who your project really rests on and what a fair share for each of them would be, all the way
down.

## Status

Version 0. One project has been run through it: [Noesis](https://github.com/WGlynn/noesis), by the same people who
wrote this. **No money has been paid.** The tool does the arithmetic and never moves money. It reads Rust projects only.

## The idea

Value is always value to someone, so there has to be a place to measure from. That place is an **anchor**: a project
that puts its own money behind what it runs on. One anchor is enough for this to work. Noesis is the first, and it has
no special position. There is no list to get on and nobody to ask. Anyone can run the same command on their own project.

Every anchor follows the same rules:

1. **You only give away your own budget.** Nothing is minted, so anchoring yourself earns nothing.
2. **A direct dependency counts only if the project stops compiling without it.** The tool removes each one from a copy
   and tries.
3. **New things start at nothing** and reach full weight after 180 days of staying in the project. What is held back
   stays with the anchor. The 180 is a choice, not a measured number.
4. **The rest is split by Shapley value.** Each direct dependency counts the same to the app and works only if
   everything under it is there, so its worth is shared among all the owners it needs, weighted by rule 3.

A bigger anchor adds more money and changes nothing else. Other anchors' payments stay the same to the cent.

## Use

Needs Python 3.12 or later, git and cargo. **`inspect` compiles the project, which runs its build scripts, so use it
only on code you trust.** Run `cargo fetch` in the project first; the removal check works offline.

    python footing.py inspect path/to/repo --name mine --budget 1000 --mine your-github-name
    python footing.py pay mine.anchor.json

`pay` prints one fingerprint (a root). Publish it, and send each owner their own proof:

    python footing.py proof mine.payout.json some-owner > proof.json
    python footing.py check proof.json ROOT

The proof shows an owner their share and that all shares add up to the total, without showing anyone else's.

## First run

Noesis, 2026-12-21, with a pretend $1,000. All 13 direct dependencies were needed, and an unused one planted as a test
was caught. $556.61 would go to 17 owners. $443.39 was held back, because several dependencies are newer than 180 days.

## What gets past it

- **Use is not worth.** Every direct dependency counts the same, however much or little it does.
- **One pointless call makes a useless package needed.** The check finds dependencies nothing uses, not weak reasons.
- **Patience.** A fake helper added inside a real dependency earns nothing at first and is paid in the end.
- **Several accounts.** One person can hold several GitHub names, or run several anchors.
- **Owners are taken from the repository link a package gives for itself.** It may name an organisation, not the person
  who does the work, or be wrong.
- **Dates come from the anchor's own git history,** which its owner could rewrite.
- **Copied-in code is not credited.** Noesis carries a copy of a Nervos library, and its authors get nothing for it
  here. Test tools and build tools are not counted either.
- **A proof covers what the anchor committed to,** not that money was sent.

## Others in this space

[Drips](https://www.drips.network) and [thanks.dev](https://thanks.dev) already split money through dependencies, and
they move real money. Trusted starting points against link rings and Shapley value are both established ideas. What
this tries is their combination, with a removal check, proofs for each owner, and an anchor anyone can run.

## Test

    python -m unittest

MIT license.
