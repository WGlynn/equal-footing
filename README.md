# Equal Footing

**Pay what you're built on.**

See it move: https://wglynn.github.io/equal-footing/

Software is an upside-down pyramid, balanced on a few volunteers. We pay the people at the bottom.

It grows like a network. Every project that joins pays the people it's built on.

A buyer pays the app. The library under it, the small tool under that, and the volunteer holding up both get nothing.
The market is working. The question is who it works for.

Equal Footing works out who your project really rests on and what a fair share for each of them would be, all the way
down.

This is for open source. Closed software can already charge, with paywalls and subscriptions. Open code has no gate, so the
people who make it are paid only if someone chooses to. Everyone whose open code you rely on gets their share, whoever
they are.

## Status

Version 0. One project is an anchor: [Noesis](https://github.com/WGlynn/noesis), by the same people who
wrote this. It also finished trial runs on three other Rust tools, on Windows only; their authors were not involved.
**No money has been paid.** The tool does the arithmetic and never moves money. It reads Rust projects only.

## The idea

Value is always value to someone, so there has to be a place to measure from. That place is an **anchor**: a project
that puts its own money behind what it runs on. One anchor is enough for this to work. Noesis is the first, and it has
no special position. There is no list to get on and nobody to ask. Anyone can run the same command on their own project.

Every anchor follows the same rules:

1. **You only give away your own budget.** Nothing is minted, so anchoring yourself earns nothing.
2. **A direct dependency counts only if the project stops compiling without it.** The tool removes each one from a copy
   and tries. If it cannot tell, that dependency's share is held, not handed to the others.
3. **New things start at nothing** and reach full weight after 180 days of staying in the project. That goes for
   packages further down too, and a package that changes owner between inspections starts over. What is held back stays
   with the anchor. The 180 is a choice, not a measured number.
4. **The rest is split by Shapley value.** Each direct dependency counts the same to the app and works only if
   everything under it is there, so its worth is shared among all the owners it needs, weighted by rule 3.

5. **Owners get a year to claim.** The year starts on the day they are told, not the day the money is set aside. After
   that, unclaimed money goes to the owners in the anchor's next round, in proportion to their shares. It never goes back
   to the anchor. The credit stays on record for good. A year is a choice, not a measured number.

A bigger anchor adds more money and changes nothing else. Other anchors' payments stay the same to the cent.

## Use

Needs Python 3.12 or later, git and cargo. **`inspect` compiles the project, which runs its build scripts, so use it
only on code you trust.** Run `cargo fetch` in the project first; the removal check works offline.

    python footing.py inspect path/to/repo --name mine --budget 1000 --mine your-github-name
    python footing.py pay mine.anchor.json

It counts what gets compiled on the computer you run it on, and that changes who is paid: a tool may need Microsoft's
packages on Windows and other people's on Linux. If you ship for several systems, run `inspect` on each, and give `pay`
all the files. Each system gets an equal part of the budget.

    python footing.py pay linux/mine.anchor.json windows/mine.anchor.json

`pay` prints one fingerprint (a root) and a total. Publish both in one public place, so everyone sees the same ones, and
send each owner their own proof:

    python footing.py proof mine.payout.json some-owner > proof.json
    python footing.py check proof.json ROOT

The proof shows an owner that their amount was committed to under that root and total. Checking it reveals a few other
amounts and subtotals, without names. It does not show that the other amounts are real, that the rules were followed, or
that money was sent. For that, publish the `.anchor.json` file too, and anyone can redo the sum.

### Setting money aside

    python footing.py record mine.payout.json
    python footing.py mark mine some-owner told --where https://link-to-the-message
    python footing.py claim mine some-owner
    python footing.py mark mine some-owner paid --where https://link-to-the-receipt
    python footing.py ledger mine

`record` adds a round to `mine.ledger.json`. Publish that file, so everyone can see who has been told and when their year
ends. `mark` also takes `declined`, which releases the money right away. Each share has its own year, so someone who
claims late loses only the oldest ones. The next `pay` adds released money by itself.

`claim` reads the owner's own GitHub account (see the next part) and writes down where they want to be paid, with a link
to the exact version of the file. A claimed share no longer runs out.

The ledger is a public promise. The anchor still holds the money, and nothing here can force it to pay.

### If someone told you that you have a share

You do not need to sign up or send anyone anything. In your GitHub account, make a public repository called `.github`
and add a file called `equal-footing.txt` with one line:

    pay-to: https://github.com/sponsors/your-name

It can be any link or address. To turn the money down, write `decline` instead. Only people who can write to that
repository can do this, which is the proof that it is you. One file works for every anchor. Anyone can read it, so do not
put anything private in it. No anchor needs your password, a key, or a payment from you.

## First run

Noesis, with a pretend $1,000. All 13 direct dependencies were needed. As of 2026-12-21, $547.54 would go to 15 owners
and $452.46 is held back, because many of the packages have been there for less than 180 days. If nothing changed for a
year, nothing would be held back. The file is in this repository, so you can get the same amounts:

    python footing.py pay examples/noesis.anchor.json --on 2026-12-21
    python footing.py pay examples/noesis.anchor.json --on 2027-12-21

The root will differ each time, because it includes fresh random salt.

## What gets past it

- **Use is not worth.** Every direct dependency counts the same, however much or little it does.
- **One pointless call makes a useless package needed.** The check finds dependencies nothing uses, not weak reasons.
- **Patience.** A fake helper added inside a real dependency earns nothing at first and is paid in the end.
- **Shape changes pay.** Splitting one library into two that are both needed doubles its slot. Copying dependencies into
  your own library, instead of depending on them, moves their share to you.
- **An anchor can stay quiet.** Money nobody was told about never runs out, but nobody can claim it either. The ledger
  shows it as not told. An anchor could also mark a share told or paid when it was not, so check the links.
- **A GitHub account is the proof.** Whoever can write to an owner's `.github` repository can claim for them. An account
  made after the share was set aside is refused, but a name taken over before that is not noticed.
- **Licenses are not checked.** The tool does not look at whether a package is really open source.
- **Several accounts.** One person can hold several GitHub names, or run several anchors.
- **Owners are taken from the repository link a package gives for itself.** It may name an organisation, not the person
  who does the work, or be wrong. Changing the links before
  the first inspection is not caught.
- **Dates come from the anchor's own git history,** which its owner could rewrite.
- **Copied-in code is not credited.** Noesis carries a copy of a Nervos library, and its authors get nothing for it
  here. Test tools, build tools, and anything the project leaves out of its Cargo workspace are not counted either.
  Noesis leaves out its on-chain programs, so `ckb-std` and `risc0-zkvm` get nothing.

## Others in this space

Most of the parts here are not new.

- [Drips](https://www.drips.network/solutions/dependency-funding) passes money on from each project to its
  dependencies, and [thanks.dev](https://thanks.dev) splits donations across a dependency tree. Canonical
  [committed $120,000](https://ubuntu.com/blog/canonical-thanks-dev-giving-back-to-open-source-developers) through it.
- [StackAid](https://github.com/stackaid/stackaid) also gave every direct dependency an equal slice, then passed up to
  half of it down.
- [Deep Funding](https://github.com/deepfunding/dependency-graph) weighs a dependency graph that starts from Ethereum.
- [fundscan](https://github.com/MAcemek/fundscan) lists who to fund across four languages, and
  [Upstream](https://github.com/PROSTLE/Upstream) pays for what an AI coding agent used.
- [cargo-machete](https://github.com/bnjbvr/cargo-machete) and [cargo-udeps](https://github.com/est31/cargo-udeps) find
  unused Rust dependencies.
- [tea](https://nesbitt.io/2026/06/11/what-happened-to-tea.html) paid tokens for dependency links, and npm was flooded with
  spam packages. That is why an anchor here can only give away its own money.

What this tries is the combination: remove it and see, wait before paying, split by Shapley value, give each owner a
proof, and let anyone be an anchor. We have not found another tool that does all of that, which does not mean there is
none.

## Test

    python -m unittest

MIT license.
