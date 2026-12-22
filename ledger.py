"""Money set aside for each owner, and what happened to it. Nothing here moves money.

Once a year has passed since an owner was told, unclaimed money is released. So is money an owner declines. Released
money goes to the owners in the next round, never back to the anchor. Money nobody was told about is never released, and
neither is money its owner has claimed."""
import datetime as dt

from core import to_cents


def deadline(told):
    """One year after the day they were told."""
    d = dt.date.fromisoformat(told)
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 February
        return dt.date(d.year + 1, 3, 1)


def state(row, on):
    if row["paid"] or row["rolled"]:
        return "paid" if row["paid"] else "rolled"
    if row["claimed"]:
        return "claimed"
    if row["declined"] or (row["told"] and on >= deadline(row["told"]["on"])):
        return "released"
    return "waiting" if row["told"] else "not told"


def released(rows, on):
    return sum(r["cents"] for r in rows if state(r, on) == "released")


def share_out(pay, extra):
    """`pay` with released money added in proportion. The anchor's kept part gets none of it."""
    if not pay or not extra:
        return pay
    more = to_cents(extra, pay)
    return {o: c + more[o] for o, c in pay.items()}


def record(rows, payout, kept):
    """The rows with this round's shares added, and the released money it used marked as rolled."""
    on = dt.date.fromisoformat(payout["on"])
    if any(r["made"] >= payout["on"] for r in rows):
        raise ValueError(f"a round from {payout['on']} or later is already recorded")
    rows = [dict(r) for r in rows]
    if payout["rolled"]:
        if payout["rolled"] != released(rows, on):
            raise ValueError("the ledger changed after this payout was worked out; run pay again")
        for r in rows:
            if state(r, on) == "released":
                r["rolled"] = payout["root"]
    return rows + [{"owner": o, "cents": c, "made": payout["on"], "root": payout["root"], "told": None, "claimed": None,
                    "paid": None, "declined": None, "rolled": None} for o, c, _ in sorted(payout["rows"]) if o != kept]


def mark(rows, owner, what, where, on, **more):
    """Note that an owner was told, claimed, was paid or declined, for every share of theirs that is still open."""
    if not where.strip():
        raise ValueError("say where this can be seen")
    rows, hit = [dict(r) for r in rows], False
    for r in rows:
        if r["owner"].lower() != owner.lower() or state(r, on) in ("paid", "rolled"):
            continue
        if on.isoformat() < r["made"]:
            raise ValueError("that is before the share was set aside")
        if what == "told" and r["told"]:
            continue  # telling someone again does not move their deadline
        if what == "told" and (r["declined"] or r["claimed"]):
            continue
        if what in ("claimed", "declined"):  # the owner may change their mind until the money has moved
            r["claimed"] = r["declined"] = None
        r[what], hit = {"on": on.isoformat(), "where": where, **more}, True
    if not hit:
        raise ValueError(f"{owner} has no open share to mark as {what}")
    return rows


def claim(rows, owner, found, on):
    """Mark what the owner's own GitHub file says. `found` comes from claim.look_up."""
    open_ = [r["made"] for r in rows if r["owner"].lower() == owner.lower() and state(r, on) not in ("paid", "rolled")]
    if open_ and found["created"] > min(open_):
        raise ValueError(f"this account was made on {found['created']}, after a share was set aside, so it may be "
                         "someone who took over the name")
    if found["pay_to"] is None:
        return mark(rows, owner, "declined", found["where"], on)
    return mark(rows, owner, "claimed", found["where"], on, pay_to=found["pay_to"])
