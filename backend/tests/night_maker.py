"""Random nights for the simulated city (simcity.py). The same seed always gives the same night, so a failure can be played again.

Stories: thefts told in four ways (id in the form, id in the text, amount only, nothing at all), in one to three payments, resting, moving on or
cashed out, at all five banks; liars who report a payment to an honest shop; quarrels over goods; honest owners and thieves who want
frozen money back; relatives reporting the same theft; questions and thanks. Faults: events twice, late or lost, a bank that is down, answers
that are lost (the request did or did not happen), a changed rule, restarts of the service.
"""
import random

from simcity import Night, pdf

NAMES = ["Rahima Khatun", "Karim Uddin", "Nasrin Akter", "Sumon Ali", "Mita Roy", "Jahid Hasan", "Farzana Islam", "Tarek Aziz"]
BANKS = ["BCB", "DOEL", "NEON", "OHB", "SKY"]
STORIES = {"UNAUTHORISED": ["amar account theke {a} taka chole gese, ami kisu kori nai", "{a} taka stolen from my account! I did not do this", "আমার অ্যাকাউন্ট থেকে {a} টাকা চুরি হয়েছে, আমি কিছু করিনি"],
           "TRICKED": ["bank theke phone korse, otp nise, tarpor {a} taka gese. protarok!", "A fake officer tricked me, scam! {a} taka gone", "ভুয়া লটারির কথা বলে {a} টাকা নিয়ে গেছে, প্রতারণা"]}
VAGUE = ["There is some unwanted transaction from my account", "amar account theke taka chole gese, ami kisu kori nai, help", "আমার অ্যাকাউন্ট থেকে টাকা চুরি হয়েছে"]


def _mule(n: Night, r: random.Random, bank: str) -> str:
    return n.account(bank, r.randrange(0, 900), years=r.choice([.05, .1, .2, 3]), usual_in=r.choice([900, 4000]), busy=2, kind=r.choice(["PERSONAL", "STUDENT"]))


def theft(n: Night, r: random.Random, clean: bool) -> None:
    home, name, when = r.choice(["BCB", "DOEL", "NEON"]), r.choice(NAMES), r.uniform(6, 40)
    victim = n.account(home, r.randrange(150_000, 500_000))
    friend = n.account(r.choice(BANKS[:3]), 9000)
    for day in (40, 20, 9):
        n.past(victim, friend, 1500, -day * 1440)
    n.innocent.add(friend)
    count, refs, total, first = r.choice([1, 1, 1, 2, 2, 3]), [], 0, when - r.uniform(2, 14)
    style = r.choice(["form", "form", "text", "amount", "vague"])
    rest: dict[str, int] = {}
    blocked: dict[str, int] = {}        # what stays in the account if a freeze comes before the thief's next move
    for i in range(count):
        amount = r.choice([r.randrange(2, 25) * 1000, r.randrange(25, 60) * 1000, r.randrange(4_000, 90_000), 130_000 if count == 1 else 30_000])
        mule = _mule(n, r, r.choice(BANKS))
        n.thieves.add(mule)
        refs.append(n.past(victim, mule, amount, first + i * .7, stolen=True))
        total += amount
        rest[mule] = rest.get(mule, 0) + amount
        what = r.random()
        if what < .35:          # passed on
            second, part = _mule(n, r, r.choice(BANKS)), int(amount * r.uniform(.3, .95))
            n.thieves.add(second)
            n.move(first + i * .7 + r.uniform(1, 12), mule, second, part)
            rest[mule] -= part
            blocked[mule] = amount
            if r.random() < .4:
                n.move(first + i * .7 + r.uniform(13, 30), second, "CASH", part // 2)
        elif what < .6:
            part = int(amount * r.uniform(.2, .9))
            n.move(first + i * .7 + r.uniform(2, 20), mule, "CASH", part)
            rest[mule] -= part
            blocked[mule] = amount
    story = r.choice(list(STORIES))
    text = r.choice(VAGUE) if style == "vague" else r.choice(STORIES[story]).format(a=total)
    if style == "text":
        text += " " + " ".join(refs)
    report = pdf(f"Police report (GD). Thana: Kotwali.\nStolen transfers: {', '.join(refs)}\nAmount: {total} Tk")
    police = r.choice(["now", "later", "none"])
    later = r.uniform(3, 15)
    helpful = r.random() < .8
    answers = {"HOW_IT_HAPPENED": r.choice(STORIES[story]).format(a=total),
               "POLICE_REPORT": {"now": report, "later": ("LATER", report, later), "none": None}[police]}
    if helpful:
        answers["TRANSACTION_ID"] = ("LATER", " ".join(refs), later) if r.random() < .3 else " ".join(refs)
        answers["AMOUNT_AND_TIME"] = f"{total} taka, 11 tar por"
    n.write(when, home, f"C-{victim}", name, [victim], text, refs[0] if style == "form" else None, answers=answers, files=[report] if r.random() < .15 else [],
            expect={"outcome": ["RECOVERED", "PARTIAL", "LOST"]} if style != "vague" or helpful else {})
    if r.random() < .25:        # a relative writes about the same transfer
        other = n.account("BCB", 4000)
        n.write(when + r.uniform(.05, 4), "BCB", f"C-{other}", "Rafiq " + name.split()[-1], [other], f"amar ammur account theke {total} taka churi hoise {refs[0]}", refs[0])
    told = style in ("form", "text", "amount") or helpful and not isinstance(answers["TRANSACTION_ID"], tuple)      # the caller says enough to find every payment
    if clean and told and when < n.minutes - 38 and len(set(rest)) == count:
        for account, amount in rest.items():
            if amount > 0 and not (account.startswith("NB") and max(amount, blocked.get(account, 0)) > 25000 and police == "none"):
                n.must_hold[account] = n.must_hold.get(account, 0) + amount
    if r.random() < .3 and not mule.startswith("SK"):       # the thief asks for the money back
        n.write(min(when + r.uniform(9, 20), n.minutes - 12), BANKS[["BC", "DW", "NB", "OH", "SK"].index(mule[:2])], f"C-{mule}", "Babul Mia", [mule],
                "amar account theke taka tulte parchi na, atke rakha hoyeche. release koren", answers={"SOURCE_OF_MONEY": "eta amar beton", "HOW_IT_HAPPENED": "kisu janina"},
                expect={"outcome": [None, "RELEASE_REFUSED"]})


def liar(n: Night, r: random.Random) -> None:
    """A payment to an honest shop is reported as theft: bought before, or for the first time."""
    bank, when = r.choice(BANKS[:3]), r.uniform(4, 50)
    who = n.account(bank, 90_000)
    shop = n.account(r.choice(BANKS[:4]), 300_000, kind="BUSINESS", years=8, usual_in=900_000, busy=200)
    n.innocent.add(shop)
    known = r.random() < .7
    if known:
        for day in (90, 60, 30):
            n.past(who, shop, 4000, -day * 1440)
    amount = r.randrange(3, 30) * 1000
    ref = n.past(who, shop, amount, when - r.uniform(3, 60))
    n.write(when, bank, f"C-{who}", r.choice(NAMES), [who], f"{amount} taka stolen from my account! freeze that account now", ref,
            answers={"HOW_IT_HAPPENED": "I did not make this payment, it was stolen"}, expect={"outcome": ["REJECTED"] if known else ["REJECTED", "LOST"]})


def quarrel(n: Night, r: random.Random) -> None:
    bank, when = r.choice(BANKS[:3]), r.uniform(4, 50)
    who, seller = n.account(bank, 60_000), n.account(r.choice(BANKS[:4]), 7000, years=r.choice([.15, 3]))
    n.innocent.add(seller)
    ref = n.past(who, seller, 8500, when - 90)
    n.write(when, bank, f"C-{who}", r.choice(NAMES), [who], "ekta phone order korsilam, seller delivery dey nai. product kharap, refund chai", ref,
            answers={"HOW_IT_HAPPENED": "seller er sathe deal korsi, delivery dey nai, refund dey na"}, expect={"outcome": ["REJECTED"]})


def honest_owner(n: Night, r: random.Random) -> None:
    """A salary frozen by mistake in an earlier shift."""
    bank, when = r.choice(BANKS[:3]), r.uniform(3, 45)
    who, boss = n.account(bank, 2000, kind="SALARY", usual_in=30_000), n.account(r.choice(BANKS[:3]), 900_000, kind="BUSINESS", years=9, usual_in=900_000)
    for month in (5, 4, 3, 2, 1):
        n.past(boss, who, 30_000, -month * 30 * 1440)
        n.past(who, "CASH", 29_000, -month * 30 * 1440 + 3000)
    n.past(boss, who, 30_000, -400)
    n.innocent.add(who)
    n.earlier_freeze(who, 30_000, {"BCB": "BC-M04", "DOEL": "DW-C11", "NEON": "NB-M03"}[bank])
    later = r.random() < .3
    n.write(when, bank, f"C-{who}", r.choice(NAMES), [who], "amar account theke taka tulte parchi na, beton atke ase. doya kore khule den",
            answers={"SOURCE_OF_MONEY": ("LATER", "eta amar beton, office theke dey", r.uniform(1, 8)) if later else "eta amar beton, office theke dey"}, expect={"outcome": ["RELEASED"]})


def small_talk(n: Night, r: random.Random) -> None:
    who = n.account("BCB", 5000)
    n.write(r.uniform(2, 60), "BCB", f"C-{who}", r.choice(NAMES), [who],
            r.choice(["Robibar bank khola thakbe?", "Thank you so much for your help!", "ধন্যবাদ, ভালো থাকবেন", "What is the limit of a student account?", "hi"]), expect={"case": False})


def random_night(seed: int, faults: bool) -> Night:
    r = random.Random(seed)
    n = Night(f"R-{100000 + seed * 2 + int(faults)}", minutes=75, seed=seed, connected=tuple(r.choice([BANKS[:4], BANKS[:4], BANKS[:3], BANKS])))
    n.must_hold = {}
    bank_trouble = faults and r.random() < .7
    for _ in range(r.choice([1, 1, 2, 2, 3])):
        theft(n, r, clean=not bank_trouble)
    for story, chance in ((liar, .5), (quarrel, .35), (honest_owner, .5), (small_talk, .4)):
        if r.random() < chance:
            story(n, r)
    if r.random() < .5:
        n.change_rule(r.uniform(8, 60))
    if faults:
        n.duplicate, n.drop, n.late = r.choice([0, .2]), r.choice([0, .1]), r.choice([0, .2])
        for _ in range(r.choice([0, 1, 2]) if bank_trouble else 0):
            since = r.uniform(5, 55)
            n.down.append((r.choice(BANKS), since, since + r.uniform(1, 12)))
        if bank_trouble and r.random() < .5:
            since = r.uniform(5, 55)
            n.lost_answers.append((since, since + r.uniform(.5, 5), r.random() < .6))
        for _ in range(r.choice([0, 0, 1, 2])):
            n.restarts.append((r.uniform(5, 70), r.uniform(1, 25)))
        n.restarts.sort()
        n.restarts = [x for i, x in enumerate(n.restarts) if i == 0 or x[0] - n.restarts[i - 1][0] > 5]
    return n
