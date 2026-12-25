"""Deterministic, mathematically verified Aptitude Assessment Engine.

Provides:
- Curated bank loader for ``backend/aptitude_bank.json`` (60 Verbal Ability +
  32+ Logical Reasoning non-arithmetic puzzles).
- 40 parameterized Numerical Ability template families (12 Easy, 20 Medium,
  8 Hard) using exact Python arithmetic (``int``, ``fractions.Fraction``,
  ``math.gcd``, ``math.lcm``) with inline correctness assertions.
- 26 parameterized Logical Reasoning template families (8 Easy, 12 Medium,
  6 Hard) using exact coordinate, calendar, angle, cipher, and set-theory
  computation with inline correctness assertions.
- Blueprint assembler ``generate_aptitude_assessment(...)`` producing exactly
  60 questions (20 per section; 6 Easy / 10 Medium / 4 Hard per section).
- Strict validator enforcing counts, schema, distinct A-D options, zero
  duplicates, syllogism Conclusion I/II consistency, and banned hedge phrases.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import random
import re
from fractions import Fraction
from typing import Any, Callable, Optional

APTITUDE_SECTIONS = ("Numerical Ability", "Logical Reasoning", "Verbal Ability")
APTITUDE_DIFFICULTY_ORDER = ("Easy", "Medium", "Hard")
APTITUDE_SECTION_COUNT = 20
APTITUDE_TOTAL_QUESTIONS = 60
APTITUDE_DIFFICULTY_TARGET = {"Easy": 6, "Medium": 10, "Hard": 4}
APTITUDE_TOTAL_DIFFICULTY_TARGET = {
    diff: count * len(APTITUDE_SECTIONS)
    for diff, count in APTITUDE_DIFFICULTY_TARGET.items()
}
VALID_OPTIONS = ("A", "B", "C", "D")

DEFAULT_APTITUDE_BANK_PATH = os.path.join(os.path.dirname(__file__), "aptitude_bank.json")

BANNED_EXPLANATION_PHRASES = (
    "oops",
    "wait correction",
    "closest",
    "not in options",
)

TemplateFn = Callable[[random.Random], dict[str, Any]]

_COMPASS_DIRS = ("North", "East", "South", "West")
_DIR_VECTORS = {
    "North": (0, 1),
    "East": (1, 0),
    "South": (0, -1),
    "West": (-1, 0),
}
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_WORD_POOL_4 = (
    "CODE", "DATA", "TEST", "JAVA", "NODE", "LINK", "BYTE", "DISK",
    "HEAT", "WIND", "PLAN", "SORT", "FAST", "RATE", "TIME", "TEAM",
    "WORK", "GRID", "LOOP", "MATH", "READ", "TASK", "PLAY", "CARD",
)
_WORD_POOL_5 = (
    "LOGIC", "ARRAY", "STACK", "QUEUE", "GRAPH", "CACHE", "CLOUD", "FRAME",
    "MODEL", "INPUT", "BUILD", "DEBUG", "PRINT", "TRAIN", "SMART", "BRAIN",
    "PLANT", "WATER", "SOLAR", "RIVER", "STONE", "CHAIR", "TABLE", "LIGHT",
)
_NAMES = (
    "Aarav", "Bhavna", "Chirag", "Diya", "Eshan", "Farah", "Gaurav", "Heena",
    "Ishaan", "Jaya", "Karan", "Leena", "Manav", "Nisha", "Omkar", "Priya",
    "Rohan", "Sneha", "Tanvi", "Varun",
)


# ---------------------------------------------------------------------------
# Formatting, Distractor & Bank Helpers
# ---------------------------------------------------------------------------

def _fmt_num(val: int | float | Fraction) -> str:
    if isinstance(val, Fraction):
        if val.denominator == 1:
            return str(val.numerator)
        if val.denominator in (2, 4, 5, 8, 10, 20, 25, 40, 50, 100):
            dec = float(val)
            return f"{dec:g}"
        return f"{val.numerator}/{val.denominator}"
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:g}"
    return str(int(val))


def _fmt_rs(val: int | Fraction) -> str:
    if isinstance(val, Fraction):
        assert val.denominator == 1, f"Expected integer rupees, got {val}"
        n = val.numerator
    else:
        n = int(val)
    return f"Rs. {n:,}"


def _build_numeric_options(
    answer: int,
    rng: random.Random,
    *,
    fmt: Callable[[int], str] = str,
    deltas: Optional[list[int]] = None,
    min_value: Optional[int] = 0,
    max_value: Optional[int] = None,
) -> tuple[dict[str, str], str]:
    ans_str = fmt(answer)
    candidates: list[int] = []
    pool = list(deltas) if deltas else []
    fallback_step = max(1, abs(answer) // 10) if answer != 0 else 2
    pool.extend([
        fallback_step, -fallback_step,
        fallback_step * 2, -fallback_step * 2,
        1, -1, 2, -2, 3, -3, 4, -4, 5, -5,
        6, -6, 8, -8, 10, -10, 12, -12, 15, -15, 20, -20, 25, -25,
        50, -50, 100, -100,
    ])
    for d in pool:
        if d == 0:
            continue
        cand = answer + d
        if min_value is not None and cand < min_value:
            continue
        if max_value is not None and cand > max_value:
            continue
        if cand != answer and cand not in candidates and fmt(cand) != ans_str:
            candidates.append(cand)
        if len(candidates) >= 8:
            break
    if min_value is not None and max_value is not None and (max_value - min_value + 1) < 4:
        raise ValueError(f"Numeric option bounds [{min_value}, {max_value}] cannot produce 4 distinct options.")
    step = 1
    while len(candidates) < 3:
        for cand in (answer + step, answer - step):
            if (min_value is None or cand >= min_value) and (max_value is None or cand <= max_value):
                if cand != answer and cand not in candidates and fmt(cand) != ans_str:
                    candidates.append(cand)
                    if len(candidates) >= 3:
                        break
        step += 1
    distractors = rng.sample(candidates[:6], 3) if len(candidates) >= 6 else candidates[:3]
    raw_choices = [ans_str] + [fmt(c) for c in distractors]
    assert len({c.lower() for c in raw_choices}) == 4, f"Duplicate formatted options: {raw_choices}"
    return _shuffle_choices(ans_str, [fmt(c) for c in distractors], rng)


def _shuffle_choices(
    correct_text: str,
    distractors: list[str],
    rng: random.Random,
) -> tuple[dict[str, str], str]:
    items = [correct_text] + list(distractors)
    if len(items) != 4:
        raise ValueError(f"Expected exactly 4 choices, got {len(items)}.")
    if len({x.strip().lower() for x in items}) != 4:
        raise ValueError(f"Options must be distinct: {items!r}")
    rng.shuffle(items)
    options = {letter: text for letter, text in zip(VALID_OPTIONS, items)}
    correct_letter = next(letter for letter, text in options.items() if text == correct_text)
    return options, correct_letter


def _make_item(
    template_id: str,
    section: str,
    difficulty: str,
    topic: str,
    question: str,
    correct_text: str,
    distractors: list[str],
    explanation: str,
    rng: random.Random,
    *,
    options_override: Optional[tuple[dict[str, str], str]] = None,
) -> dict[str, Any]:
    if options_override is not None:
        options, correct = options_override
    else:
        options, correct = _shuffle_choices(correct_text, distractors, rng)
    return {
        "template_id": template_id,
        "section": section,
        "difficulty": difficulty,
        "topic": topic,
        "question": question.strip(),
        "options": options,
        "correct": correct,
        "explanation": explanation.strip(),
    }


def _fraction_distractors(ans: Fraction, rng: random.Random, extra: list[Fraction]) -> list[str]:
    ans_str = f"{ans.numerator}/{ans.denominator}"
    seen = {ans_str}
    picked: list[str] = []
    pool = list(extra)
    for delta_n in (1, -1, 2, -2, 3, -3):
        if ans.numerator + delta_n > 0:
            f = Fraction(ans.numerator + delta_n, ans.denominator)
            if 0 < f < 1:
                pool.append(f)
    for delta_d in (1, -1, 2, -2, 3, -3, 4, -4):
        if ans.denominator + delta_d > ans.numerator > 0:
            pool.append(Fraction(ans.numerator, ans.denominator + delta_d))
    rng.shuffle(pool)
    for f in pool:
        if f <= 0 or f >= 1:
            continue
        s = f"{f.numerator}/{f.denominator}"
        if s not in seen:
            seen.add(s)
            picked.append(s)
        if len(picked) == 3:
            break
    denom = max(ans.denominator + 1, 5)
    num = 1
    while len(picked) < 3:
        f = Fraction(num, denom)
        s = f"{f.numerator}/{f.denominator}"
        if 0 < f < 1 and s not in seen:
            seen.add(s)
            picked.append(s)
        num += 1
        if num >= denom:
            denom += 1
            num = 1
    return picked


def _shift_word(word: str, shift: int) -> str:
    return "".join(chr((ord(ch) - 65 + shift) % 26 + 65) for ch in word.upper())


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n == 2:
        return True
    if n % 2 == 0:
        return False
    d = 3
    while d * d <= n:
        if n % d == 0:
            return False
        d += 2
    return True


def _quadrant(x: int, y: int) -> str:
    assert x != 0 and y != 0, f"Expected non-axis coordinate, got ({x}, {y})"
    ns = "North" if y > 0 else "South"
    ew = "East" if x > 0 else "West"
    return f"{ns}-{ew}"


def _turn_dir(direction: str, turn: str) -> str:
    idx = _COMPASS_DIRS.index(direction)
    if turn == "right":
        return _COMPASS_DIRS[(idx + 1) % 4]
    if turn == "left":
        return _COMPASS_DIRS[(idx - 1) % 4]
    if turn == "opposite":
        return _COMPASS_DIRS[(idx + 2) % 4]
    raise ValueError(f"Unknown turn: {turn}")


def _eval_coded_expr(tokens: list[Any], op_map: dict[str, str]) -> Fraction:
    """Evaluate a flat token sequence with standard BODMAS precedence using Fraction."""
    translated = [op_map[t] if isinstance(t, str) and t in op_map else t for t in tokens]
    # Pass 1: handle * and /
    reduced: list[Any] = [Fraction(translated[0])]
    i = 1
    while i < len(translated):
        op = translated[i]
        rhs = Fraction(translated[i + 1])
        if op == "*":
            reduced[-1] = reduced[-1] * rhs
        elif op == "/":
            assert rhs != 0
            reduced[-1] = reduced[-1] / rhs
        else:
            reduced.extend([op, rhs])
        i += 2
    # Pass 2: handle + and -
    val = reduced[0]
    i = 1
    while i < len(reduced):
        op = reduced[i]
        rhs = reduced[i + 1]
        val = val + rhs if op == "+" else val - rhs
        i += 2
    return val


def load_aptitude_bank(bank_path: Optional[str] = None) -> list[dict[str, Any]]:
    path = bank_path or DEFAULT_APTITUDE_BANK_PATH
    with open(path, "r", encoding="utf-8") as handle:
        items = json.load(handle)
    if not isinstance(items, list):
        raise ValueError("Aptitude bank JSON must be a list of question objects.")
    return items


# ---------------------------------------------------------------------------
# Numerical Ability Templates — Easy (12)
# ---------------------------------------------------------------------------

def _num_easy_percentage_value(rng: random.Random) -> dict[str, Any]:
    pct = rng.choice([5, 8, 12, 15, 16, 18, 20, 24, 25, 30, 35, 40, 45, 55, 60, 65, 75])
    base = rng.randrange(200, 1801, 100)
    ans = (pct * base) // 100
    assert ans * 100 == pct * base
    opts, corr = _build_numeric_options(ans, rng, deltas=[-base // 20, base // 20, -20, 20, -10, 10], min_value=1)
    return _make_item(
        "num_easy_percentage_value", "Numerical Ability", "Easy", "Percentages",
        f"What is {pct}% of {base:,}?",
        "", [], f"{pct}% of {base:,} = ({pct}/100) × {base:,} = {ans:,}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_simple_interest_amount(rng: random.Random) -> dict[str, Any]:
    p = rng.randrange(2000, 12001, 500)
    r = rng.choice([4, 5, 6, 8, 10, 12])
    t = rng.choice([2, 3, 4, 5])
    si = (p * r * t) // 100
    assert si * 100 == p * r * t
    amount = p + si
    opts, corr = _build_numeric_options(
        amount, rng, fmt=_fmt_rs,
        deltas=[si, -si, -p * r // 100, p * r // 100, -250, 250, -500, 500],
        min_value=p + 1,
    )
    return _make_item(
        "num_easy_simple_interest_amount", "Numerical Ability", "Easy", "Simple Interest",
        f"A sum of {_fmt_rs(p)} is invested at {r}% simple interest per annum. What will be the total amount after {t} years?",
        "", [], f"SI = ({p} × {r} × {t}) / 100 = {_fmt_rs(si)}. Total amount = {_fmt_rs(p)} + {_fmt_rs(si)} = {_fmt_rs(amount)}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_ratio_split(rng: random.Random) -> dict[str, Any]:
    a, b = rng.choice([(2, 3), (3, 4), (3, 5), (4, 5), (5, 7), (7, 9), (4, 7), (5, 8)])
    k = rng.randint(5, 18)
    total = k * (a + b)
    ask_larger = rng.choice([True, False])
    ans = k * (b if ask_larger else a)
    other = k * (a if ask_larger else b)
    assert ans + other == total
    label = "larger" if ask_larger else "smaller"
    opts, corr = _build_numeric_options(
        ans, rng, deltas=[other - ans, k, -k, 2 * k, -2 * k, 1, -1], min_value=1,
    )
    return _make_item(
        "num_easy_ratio_split", "Numerical Ability", "Easy", "Ratios",
        f"Two numbers are in the ratio {a}:{b} and their sum is {total}. What is the {label} number?",
        "", [], f"Sum of ratio parts = {a} + {b} = {a + b}. One part = {total}/{a + b} = {k}. The {label} number = {b if ask_larger else a} × {k} = {ans}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_average_shift(rng: random.Random) -> dict[str, Any]:
    n = rng.randint(5, 10)
    avg = rng.randint(25, 65)
    mode = rng.choice(["remove", "add"])
    if mode == "remove":
        valid_deltas = [d for d in range(-6, 7) if d != 0 and avg + d * (n - 1) > 0]
        delta = rng.choice(valid_deltas)
        removed = avg + delta * (n - 1)
        new_total = n * avg - removed
        assert new_total % (n - 1) == 0 and removed > 0
        ans = new_total // (n - 1)
        q = f"The average of {n} numbers is {avg}. If the number {removed} is removed, what is the average of the remaining {n - 1} numbers?"
        expl = f"Original total = {n} × {avg} = {n * avg}. New total = {n * avg} - {removed} = {new_total}. New average = {new_total}/{n - 1} = {ans}."
    else:
        valid_deltas = [d for d in range(-6, 7) if d != 0 and avg + d * (n + 1) > 0]
        delta = rng.choice(valid_deltas)
        added = avg + delta * (n + 1)
        new_total = n * avg + added
        assert new_total % (n + 1) == 0 and added > 0
        ans = new_total // (n + 1)
        q = f"The average of {n} numbers is {avg}. If {added} is included as an extra number, what is the new average?"
        expl = f"Original total = {n} × {avg} = {n * avg}. New total = {n * avg} + {added} = {new_total}. New average = {new_total}/{n + 1} = {ans}."
    opts, corr = _build_numeric_options(ans, rng, deltas=[-2, -1, 1, 2, 3, -3, 4, -4], min_value=1)
    return _make_item("num_easy_average_shift", "Numerical Ability", "Easy", "Averages", q, "", [], expl, rng, options_override=(opts, corr))


def _num_easy_profit_loss_pct(rng: random.Random) -> dict[str, Any]:
    cp = rng.randrange(200, 1501, 100)
    pct = rng.choice([10, 12, 15, 16, 20, 24, 25, 30, 40])
    is_profit = rng.choice([True, False])
    change = (cp * pct) // 100
    assert change * 100 == cp * pct
    sp = cp + change if is_profit else cp - change
    word = "profit" if is_profit else "loss"
    opts, corr = _build_numeric_options(
        pct, rng, fmt=lambda x: f"{x}%", deltas=[-5, 5, -4, 4, -2, 2, 10, -10], min_value=1, max_value=95,
    )
    return _make_item(
        "num_easy_profit_loss_pct", "Numerical Ability", "Easy", "Profit & Loss",
        f"A shopkeeper buys an article for {_fmt_rs(cp)} and sells it for {_fmt_rs(sp)}. What is the {word} percentage?",
        "", [], f"{word.capitalize()} = {_fmt_rs(abs(sp - cp))}. {word.capitalize()}% = ({abs(sp - cp)}/{cp}) × 100 = {pct}%.",
        rng, options_override=(opts, corr),
    )


def _num_easy_speed_distance_time(rng: random.Random) -> dict[str, Any]:
    speed = rng.choice([36, 40, 45, 48, 50, 54, 60, 65, 72, 75, 80])
    hours = rng.choice([2, 3, 4, 5, 6])
    dist = speed * hours
    ask = rng.choice(["distance", "time", "speed"])
    if ask == "distance":
        q = f"A car travels at a constant speed of {speed} km/h for {hours} hours. What distance does it cover?"
        opts, corr = _build_numeric_options(dist, rng, fmt=lambda x: f"{x} km", deltas=[-speed, speed, -20, 20, -15, 15], min_value=10)
        expl = f"Distance = Speed × Time = {speed} × {hours} = {dist} km."
    elif ask == "time":
        q = f"A train travels {dist} km at a constant speed of {speed} km/h. How many hours does the journey take?"
        opts, corr = _build_numeric_options(hours, rng, fmt=lambda x: f"{x} hours", deltas=[-1, 1, 2, -2, 3], min_value=1)
        expl = f"Time = Distance / Speed = {dist} / {speed} = {hours} hours."
    else:
        q = f"A cyclist covers {dist} km in {hours} hours at a constant speed. What is the speed in km/h?"
        opts, corr = _build_numeric_options(speed, rng, fmt=lambda x: f"{x} km/h", deltas=[-5, 5, -10, 10, -4, 4], min_value=5)
        expl = f"Speed = Distance / Time = {dist} / {hours} = {speed} km/h."
    return _make_item("num_easy_speed_distance_time", "Numerical Ability", "Easy", "Speed, Time & Distance", q, "", [], expl, rng, options_override=(opts, corr))


def _num_easy_lcm_hcf_product(rng: random.Random) -> dict[str, Any]:
    g = rng.randint(4, 15)
    p, q_val = rng.choice([(3, 4), (3, 5), (4, 5), (5, 6), (5, 7), (4, 7), (3, 8), (5, 8), (7, 9)])
    n1, n2 = g * p, g * q_val
    hcf = math.gcd(n1, n2)
    lcm = math.lcm(n1, n2)
    assert hcf == g and lcm == g * p * q_val
    product = lcm * hcf
    assert product == n1 * n2
    opts, corr = _build_numeric_options(
        product, rng, deltas=[lcm, -lcm, hcf * 10, -hcf * 10, lcm * 2, -hcf * 5, 100, -100], min_value=lcm,
    )
    return _make_item(
        "num_easy_lcm_hcf_product", "Numerical Ability", "Easy", "HCF & LCM",
        f"The LCM of two positive integers is {lcm} and their HCF is {hcf}. What is the product of the two numbers?",
        "", [], f"For any two positive integers, Product = LCM × HCF = {lcm} × {hcf} = {product}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_binary_to_decimal(rng: random.Random) -> dict[str, Any]:
    val = rng.randint(21, 119)
    bits = bin(val)[2:]
    assert int(bits, 2) == val
    terms = [f"2^{len(bits) - 1 - i}" for i, b in enumerate(bits) if b == "1"]
    vals = [str(2 ** (len(bits) - 1 - i)) for i, b in enumerate(bits) if b == "1"]
    opts, corr = _build_numeric_options(val, rng, deltas=[-8, 8, -4, 4, -2, 2, -1, 1], min_value=1)
    return _make_item(
        "num_easy_binary_to_decimal", "Numerical Ability", "Easy", "Number Systems",
        f"Convert the binary number {bits}₂ to its decimal equivalent.",
        "", [], f"{bits}₂ = {' + '.join(terms)} = {' + '.join(vals)} = {val}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_simple_work_rate(rng: random.Random) -> dict[str, Any]:
    a, b = rng.choice([(6, 12), (10, 15), (12, 24), (15, 30), (20, 30), (12, 36), (18, 36), (15, 60), (24, 48)])
    combined = Fraction(1, a) + Fraction(1, b)
    days = Fraction(1, 1) / combined
    assert days.denominator == 1
    ans = days.numerator
    opts, corr = _build_numeric_options(ans, rng, fmt=lambda x: f"{x} days", deltas=[-2, -1, 1, 2, 3, 4], min_value=1)
    return _make_item(
        "num_easy_simple_work_rate", "Numerical Ability", "Easy", "Time & Work",
        f"A can complete a task in {a} days and B can complete the same task in {b} days. Working together, in how many days will they finish the task?",
        "", [], f"Combined daily rate = 1/{a} + 1/{b} = {combined.numerator}/{combined.denominator}. Time = {combined.denominator}/{combined.numerator} = {ans} days.",
        rng, options_override=(opts, corr),
    )


def _num_easy_single_discount(rng: random.Random) -> dict[str, Any]:
    mp = rng.randrange(400, 3001, 100)
    disc = rng.choice([5, 10, 12, 15, 20, 25, 30, 35, 40])
    off = (mp * disc) // 100
    assert off * 100 == mp * disc
    sp = mp - off
    opts, corr = _build_numeric_options(
        sp, rng, fmt=_fmt_rs, deltas=[-off // 2 if off >= 20 else -20, off // 2 if off >= 20 else 20, -50, 50, -100, 100, off], min_value=1,
    )
    return _make_item(
        "num_easy_single_discount", "Numerical Ability", "Easy", "Discounts",
        f"A jacket has a marked price of {_fmt_rs(mp)} and is sold at a discount of {disc}%. What is its selling price?",
        "", [], f"Discount = {disc}% of {mp} = {_fmt_rs(off)}. Selling price = {_fmt_rs(mp)} - {_fmt_rs(off)} = {_fmt_rs(sp)}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_direct_proportion(rng: random.Random) -> dict[str, Any]:
    n1 = rng.randint(4, 12)
    unit = rng.randint(15, 65)
    c1 = n1 * unit
    n2 = rng.randint(n1 + 2, n1 + 14)
    ans = n2 * unit
    opts, corr = _build_numeric_options(ans, rng, fmt=_fmt_rs, deltas=[-unit, unit, -2 * unit, 2 * unit, -10, 10], min_value=1)
    return _make_item(
        "num_easy_direct_proportion", "Numerical Ability", "Easy", "Direct Proportion",
        f"If {n1} identical notebooks cost {_fmt_rs(c1)}, what is the cost of {n2} such notebooks?",
        "", [], f"Cost per notebook = {c1}/{n1} = {_fmt_rs(unit)}. Cost of {n2} notebooks = {n2} × {unit} = {_fmt_rs(ans)}.",
        rng, options_override=(opts, corr),
    )


def _num_easy_age_sum(rng: random.Random) -> dict[str, Any]:
    a, b = rng.choice([(2, 3), (3, 4), (3, 5), (4, 5), (2, 5), (5, 7)])
    k = rng.randint(3, 9)
    total = k * (a + b)
    yrs = rng.randint(3, 8)
    elder_now = k * b
    ans = elder_now + yrs
    opts, corr = _build_numeric_options(
        ans, rng, fmt=lambda x: f"{x} years", deltas=[-yrs, yrs, -k, k, -3, 3, -2, 2], min_value=1,
    )
    return _make_item(
        "num_easy_age_sum", "Numerical Ability", "Easy", "Ages",
        f"The present ages of two siblings are in the ratio {a}:{b}, and the sum of their present ages is {total} years. What will be the elder sibling's age after {yrs} years?",
        "", [], f"One ratio unit = {total}/({a}+{b}) = {k} years. Elder's present age = {b} × {k} = {elder_now} years. After {yrs} years: {elder_now} + {yrs} = {ans} years.",
        rng, options_override=(opts, corr),
    )


# ---------------------------------------------------------------------------
# Numerical Ability Templates — Medium (20)
# ---------------------------------------------------------------------------

def _num_med_compound_interest(rng: random.Random) -> dict[str, Any]:
    r, denom = rng.choice([(5, 20), (10, 10), (20, 5), (4, 25), (25, 4)])
    years = 2 if denom >= 20 else rng.choice([2, 3])
    mult = rng.randint(2, 8) if (denom ** years) <= 625 else rng.randint(2, 5)
    p = mult * (denom ** years)
    amount_f = p * (Fraction(100 + r, 100) ** years)
    assert amount_f.denominator == 1
    amount = amount_f.numerator
    ci = amount - p
    si = (p * r * years) // 100
    assert ci > si
    opts, corr = _build_numeric_options(
        amount, rng, fmt=_fmt_rs,
        deltas=[si - ci, (amount - p) // 5, -(amount - p) // 5, -100, 100, -50, 50, 200],
        min_value=p + 1,
    )
    return _make_item(
        "num_med_compound_interest", "Numerical Ability", "Medium", "Compound Interest",
        f"What exact amount will {_fmt_rs(p)} grow to in {years} years at {r}% per annum compound interest compounded annually?",
        "", [], f"Amount = {p} × (1 + {r}/100)^{years} = {_fmt_rs(amount)} (compound interest = {_fmt_rs(ci)}).",
        rng, options_override=(opts, corr),
    )


def _num_med_pipes_cisterns(rng: random.Random) -> dict[str, Any]:
    a, b, c = rng.choice([
        (12, 15, 20), (10, 12, 60), (10, 20, 40), (15, 20, 60),
        (12, 18, 36), (20, 30, 60), (12, 20, 15), (15, 30, 20), (16, 24, 48),
    ])
    rate = Fraction(1, a) + Fraction(1, b) - Fraction(1, c)
    assert rate > 0
    ans_f = Fraction(1, 1) / rate
    assert ans_f.denominator == 1
    ans = ans_f.numerator
    opts, corr = _build_numeric_options(ans, rng, fmt=lambda x: f"{x} minutes", deltas=[-3, -2, -1, 1, 2, 3, 4], min_value=1)
    return _make_item(
        "num_med_pipes_cisterns", "Numerical Ability", "Medium", "Pipes & Cisterns",
        f"Pipes A and B can fill a tank in {a} minutes and {b} minutes respectively, while a drain pipe C can empty the full tank in {c} minutes. If all three pipes are opened together, how many minutes will it take to fill the empty tank?",
        "", [], f"Net rate = 1/{a} + 1/{b} - 1/{c} = {rate.numerator}/{rate.denominator} tank/min. Time = {rate.denominator}/{rate.numerator} = {ans} minutes.",
        rng, options_override=(opts, corr),
    )


def _num_med_trains_relative_speed(rng: random.Random) -> dict[str, Any]:
    direction = rng.choice(["opposite", "same"])
    if direction == "opposite":
        s1_ms = rng.randint(10, 20)
        s2_ms = rng.randint(8, 18)
        rel_ms = s1_ms + s2_ms
    else:
        s2_ms = rng.randint(8, 15)
        s1_ms = s2_ms + rng.randint(5, 12)
        rel_ms = s1_ms - s2_ms
    min_t = max(10, (240 + rel_ms - 1) // rel_ms)
    t = rng.randint(min_t, min_t + 14)
    total_len = rel_ms * t
    l1 = rng.randrange(90, total_len - 89, 10)
    l2 = total_len - l1
    assert l1 > 0 and l2 > 0 and (l1 + l2) % rel_ms == 0
    s1_kmh = s1_ms * Fraction(18, 5)
    s2_kmh = s2_ms * Fraction(18, 5)
    # Use clean m/s or exact km/h when divisible by 5
    if s1_kmh.denominator == 1 and s2_kmh.denominator == 1:
        speed_txt = f"{s1_kmh.numerator} km/h and {s2_kmh.numerator} km/h"
        expl_speed = f"Relative speed = {abs(s1_kmh.numerator + (s2_kmh.numerator if direction == 'opposite' else -s2_kmh.numerator))} km/h = {rel_ms} m/s."
    else:
        speed_txt = f"{s1_ms} m/s and {s2_ms} m/s"
        expl_speed = f"Relative speed = {rel_ms} m/s."
    word = "opposite directions" if direction == "opposite" else "the same direction (the faster overtaking the slower)"
    opts, corr = _build_numeric_options(t, rng, fmt=lambda x: f"{x} seconds", deltas=[-4, -2, -1, 1, 2, 4, 5], min_value=1)
    return _make_item(
        "num_med_trains_relative_speed", "Numerical Ability", "Medium", "Trains & Relative Speed",
        f"Two trains of lengths {l1} m and {l2} m travel at {speed_txt} in {word}. How many seconds do they take to completely cross each other?",
        "", [], f"Total distance = {l1} + {l2} = {total_len} m. {expl_speed} Time = {total_len}/{rel_ms} = {t} seconds.",
        rng, options_override=(opts, corr),
    )


def _num_med_mixture_alligation(rng: random.Random) -> dict[str, Any]:
    low, high, target = rng.choice([
        (20, 50, 30), (15, 45, 25), (10, 40, 20), (30, 60, 42),
        (25, 65, 40), (12, 36, 20), (20, 60, 35), (18, 48, 30),
    ])
    w_low = high - target
    w_high = target - low
    g = math.gcd(w_low, w_high)
    r1, r2 = w_low // g, w_high // g
    assert r1 * low + r2 * high == (r1 + r2) * target
    k = rng.randint(3, 10)
    vol_high = r2 * k
    vol_low = r1 * k
    opts, corr = _build_numeric_options(
        vol_high, rng, fmt=lambda x: f"{x} L", deltas=[-k, k, -2 * k, 2 * k, -5, 5, vol_low - vol_high], min_value=1,
    )
    return _make_item(
        "num_med_mixture_alligation", "Numerical Ability", "Medium", "Mixture & Alligation",
        f"How many liters of a {high}% acid solution must be mixed with {vol_low} L of a {low}% acid solution to obtain a {target}% acid solution?",
        "", [], f"By alligation, ratio (low:high) = ({high}-{target}):({target}-{low}) = {r1}:{r2}. So high-strength volume = {vol_low} × ({r2}/{r1}) = {vol_high} L.",
        rng, options_override=(opts, corr),
    )


def _num_med_successive_discounts(rng: random.Random) -> dict[str, Any]:
    d1, d2 = rng.choice([(10, 20), (20, 25), (15, 20), (20, 30), (10, 30), (25, 40), (10, 40), (20, 50)])
    net_f = Fraction(d1 + d2, 1) - Fraction(d1 * d2, 100)
    assert net_f.denominator == 1
    net = net_f.numerator
    opts, corr = _build_numeric_options(
        net, rng, fmt=lambda x: f"{x}%",
        deltas=[d1 + d2 - net, -2, 2, -4, 4, -5, 5, 3],
        min_value=1, max_value=95,
    )
    return _make_item(
        "num_med_successive_discounts", "Numerical Ability", "Medium", "Discounts",
        f"What single equivalent discount equals two successive discounts of {d1}% and {d2}%?",
        "", [], f"Net discount = {d1} + {d2} - ({d1}×{d2})/100 = {d1 + d2} - {(d1 * d2) // 100} = {net}%.",
        rng, options_override=(opts, corr),
    )


def _num_med_boats_streams(rng: random.Random) -> dict[str, Any]:
    v = rng.randint(2, 5)
    u = v + rng.randint(5, 11)
    up, down = u - v, u + v
    t_up = rng.randint(2, 5)
    t_down = rng.randint(2, 5)
    d_up = up * t_up
    d_down = down * t_down
    assert d_up // up == t_up and d_down // down == t_down
    q = f"A boat's speed in still water is {u} km/h and the stream flows at {v} km/h. What is the total time to travel {d_up} km upstream and {d_down} km downstream?"
    total_t = t_up + t_down
    opts, corr = _build_numeric_options(total_t, rng, fmt=lambda x: f"{x} hours", deltas=[-2, -1, 1, 2, 3], min_value=1)
    return _make_item(
        "num_med_boats_streams", "Numerical Ability", "Medium", "Boats & Streams",
        q, "", [],
        f"Upstream speed = {u}-{v} = {up} km/h (time = {d_up}/{up} = {t_up} h). Downstream speed = {u}+{v} = {down} km/h (time = {d_down}/{down} = {t_down} h). Total = {total_t} hours.",
        rng, options_override=(opts, corr),
    )


def _num_med_partnership_profit(rng: random.Random) -> dict[str, Any]:
    a_inv = rng.randrange(2000, 8001, 1000)
    b_inv = rng.randrange(3000, 9001, 1000)
    while b_inv == a_inv:
        b_inv = rng.randrange(3000, 9001, 1000)
    assert a_inv != b_inv
    t1 = rng.choice([4, 6, 8, 9, 10, 12])
    t2 = rng.choice([4, 6, 8, 9, 10, 12])
    w1, w2 = a_inv * t1, b_inv * t2
    g = math.gcd(w1, w2)
    r1, r2 = w1 // g, w2 // g
    mult = rng.randint(500, 2500)
    profit = mult * (r1 + r2)
    a_share = mult * r1
    b_share = mult * r2
    assert a_share + b_share == profit
    opts, corr = _build_numeric_options(
        a_share, rng, fmt=_fmt_rs,
        deltas=[b_share - a_share, -mult, mult, -500, 500, -1000, 1000], min_value=1,
    )
    return _make_item(
        "num_med_partnership_profit", "Numerical Ability", "Medium", "Partnership",
        f"A invests {_fmt_rs(a_inv)} for {t1} months and B invests {_fmt_rs(b_inv)} for {t2} months in a business. Out of a total profit of {_fmt_rs(profit)}, what is A's share?",
        "", [], f"Profit ratio A:B = ({a_inv}×{t1}):({b_inv}×{t2}) = {r1}:{r2}. A's share = {profit} × {r1}/{r1 + r2} = {_fmt_rs(a_share)}.",
        rng, options_override=(opts, corr),
    )


def _num_med_weighted_average(rng: random.Random) -> dict[str, Any]:
    n1 = rng.randint(15, 35)
    n2 = rng.randint(15, 35)
    m1 = rng.randint(50, 75)
    step = rng.randint(1, 5)
    total_n = n1 + n2
    # Ensure exact integer weighted mean by making n2 * (m2 - m1) divisible by (n1 + n2)
    g = math.gcd(n2, total_n)
    step_d = total_n // g
    diff = step_d * rng.randint(1, 2)
    while diff < 4:
        diff += step_d
    if diff > 35:
        n1, n2 = 20, 30
        total_n = 50
        diff = 10
    m2 = m1 + diff
    avg_f = Fraction(n1 * m1 + n2 * m2, total_n)
    assert avg_f.denominator == 1
    avg = avg_f.numerator
    opts, corr = _build_numeric_options(avg, rng, deltas=[-3, -2, -1, 1, 2, 3, 4], min_value=min(m1, m2), max_value=max(m1, m2))
    return _make_item(
        "num_med_weighted_average", "Numerical Ability", "Medium", "Weighted Average",
        f"Section A has {n1} students with an average score of {m1}, and Section B has {n2} students with an average score of {m2}. What is the combined average score of all {total_n} students?",
        "", [], f"Total score = ({n1}×{m1}) + ({n2}×{m2}) = {n1 * m1 + n2 * m2}. Combined average = {n1 * m1 + n2 * m2}/{total_n} = {avg}.",
        rng, options_override=(opts, corr),
    )


def _num_med_linear_word_problem(rng: random.Random) -> dict[str, Any]:
    x = rng.randint(8, 28)
    y = rng.randint(6, 24)
    p1 = rng.randint(15, 30)
    p2 = p1 + rng.randint(10, 25)
    total_items = x + y
    total_cost = x * p1 + y * p2
    assert x * p1 + y * p2 == total_cost and p2 > p1
    opts, corr = _build_numeric_options(y, rng, deltas=[-4, -3, -2, -1, 1, 2, 3, 4, x - y], min_value=1, max_value=total_items - 1)
    return _make_item(
        "num_med_linear_word_problem", "Numerical Ability", "Medium", "Linear Equations",
        f"An event sold {total_items} tickets of two types: regular at {_fmt_rs(p1)} and VIP at {_fmt_rs(p2)}, collecting {_fmt_rs(total_cost)} in total. How many VIP tickets were sold?",
        "", [], f"Let VIP = y. Then {p2}y + {p1}({total_items}-y) = {total_cost} ⇒ {p2 - p1}y = {total_cost - p1 * total_items} ⇒ y = {y}.",
        rng, options_override=(opts, corr),
    )


def _num_med_permutations_combinations(rng: random.Random) -> dict[str, Any]:
    if rng.choice([True, False]):
        n = rng.randint(6, 10)
        r = rng.randint(2, 4)
        ans = math.comb(n, r)
        q = f"In how many distinct ways can a committee of {r} members be selected from a group of {n} applicants?"
        expl = f"Order does not matter, so C({n}, {r}) = {n}! / ({r}! × {n - r}!) = {ans}."
        deltas = [math.perm(n, r) - ans, -5, 5, -10, 10, -2, 2]
    else:
        n = rng.randint(5, 8)
        r = 3
        ans = math.perm(n, r)
        q = f"How many distinct 3-letter codes without repeated letters can be formed using the first {n} uppercase English letters?"
        expl = f"Order matters without repetition, so P({n}, 3) = {n} × {n - 1} × {n - 2} = {ans}."
        deltas = [math.comb(n, r) - ans, -n, n, -2 * n, 2 * n, -6, 6]
    opts, corr = _build_numeric_options(ans, rng, deltas=deltas, min_value=1)
    return _make_item("num_med_permutations_combinations", "Numerical Ability", "Medium", "Permutations & Combinations", q, "", [], expl, rng, options_override=(opts, corr))


def _num_med_single_probability(rng: random.Random) -> dict[str, Any]:
    mode = rng.choice(["same_color", "two_dice_sum"])
    if mode == "same_color":
        r = rng.randint(2, 5)
        b = rng.randint(2, 5)
        g = rng.randint(2, 5)
        total = r + b + g
        fav = math.comb(r, 2) + math.comb(b, 2) + math.comb(g, 2)
        denom = math.comb(total, 2)
        ans = Fraction(fav, denom)
        assert 0 < ans < 1
        raw_ratio = f"{fav}/{denom}"
        red_ratio = f"{ans.numerator}/{ans.denominator}"
        prob_eq = raw_ratio if raw_ratio == red_ratio else f"{raw_ratio} = {red_ratio}"
        q = (
            f"A bag contains {r} red, {b} blue, and {g} green balls. Two balls are drawn at random "
            f"without replacement. What is the probability that both balls are the same color?"
        )
        expl = (
            f"Total ways = C({total}, 2) = {denom}. "
            f"Favorable ways = C({r}, 2) + C({b}, 2) + C({g}, 2) = "
            f"{math.comb(r, 2)} + {math.comb(b, 2)} + {math.comb(g, 2)} = {fav}. "
            f"Probability = {prob_eq}."
        )
        extra = [
            Fraction(r * r + b * b + g * g, total * total),
            Fraction(1, 1) - ans,
            Fraction(math.comb(r, 2), denom),
            Fraction(fav + 1, denom),
        ]
    else:
        target = rng.choice([4, 5, 6, 7, 8, 9, 10])
        pairs = [(i, j) for i in range(1, 7) for j in range(1, 7) if i + j == target]
        fav = len(pairs)
        denom = 36
        ans = Fraction(fav, denom)
        assert 0 < ans < 1
        raw_ratio = f"{fav}/{denom}"
        red_ratio = f"{ans.numerator}/{ans.denominator}"
        prob_eq = raw_ratio if raw_ratio == red_ratio else f"{raw_ratio} = {red_ratio}"
        pair_txt = ", ".join(f"({i},{j})" for i, j in pairs)
        q = (
            f"Two fair six-sided dice are rolled simultaneously. "
            f"What is the probability that the sum of the two numbers shown is {target}?"
        )
        expl = (
            f"Total outcomes = 6 × 6 = 36. Outcomes summing to {target}: {pair_txt} ({fav} outcomes). "
            f"Probability = {prob_eq}."
        )
        extra = [
            Fraction(fav + 1, 36),
            Fraction(fav - 1, 36),
            Fraction(1, 1) - ans,
            Fraction(target, 36),
        ]
    distractors = _fraction_distractors(ans, rng, extra)
    return _make_item(
        "num_med_single_probability", "Numerical Ability", "Medium", "Probability",
        q, f"{ans.numerator}/{ans.denominator}", distractors, expl, rng,
    )


def _num_med_work_join_leave(rng: random.Random) -> dict[str, Any]:
    a, b, k, rem_days = rng.choice([
        (12, 24, 3, 6), (15, 30, 3, 8), (18, 36, 3, 10),
        (12, 18, 2, 6), (20, 30, 5, 9), (16, 48, 4, 9),
    ])
    work_done = Fraction(k, a)
    rem_work = Fraction(1, 1) - work_done
    combined = Fraction(1, a) + Fraction(1, b)
    calc_rem = rem_work / combined
    assert calc_rem == Fraction(rem_days, 1), f"Got {calc_rem}, expected {rem_days}"
    opts, corr = _build_numeric_options(rem_days, rng, fmt=lambda x: f"{x} days", deltas=[-3, -2, -1, 1, 2, 3, 4], min_value=1)
    return _make_item(
        "num_med_work_join_leave", "Numerical Ability", "Medium", "Time & Work",
        f"A can finish a job in {a} days and B in {b} days. A works alone for {k} days and then B joins A. How many more days will they take together to finish the remaining job?",
        "", [],
        f"After {k} days A finishes {k}/{a} = {work_done}. Remaining = {rem_work}. Combined rate = 1/{a} + 1/{b} = {combined}. Remaining time = ({rem_work})/({combined}) = {rem_days} days.",
        rng, options_override=(opts, corr),
    )


def _num_med_marked_price_profit(rng: random.Random) -> dict[str, Any]:
    m, d = rng.choice([(20, 10), (25, 12), (40, 20), (50, 20), (30, 10), (40, 25), (60, 25), (25, 20), (50, 30)])
    sp_f = Fraction(100 + m, 100) * Fraction(100 - d, 100) * 100
    assert sp_f.denominator == 1
    diff = sp_f.numerator - 100
    label = "profit" if diff > 0 else ("loss" if diff < 0 else "no profit, no loss")
    if diff == 0:
        opts, corr = _shuffle_choices("0% (no profit, no loss)", ["5% profit", "5% loss", "10% profit"], rng)
        expl = f"Assume CP = 100. MP = {100 + m}. SP = {100 + m} × {100 - d}% = 100, so net result is 0% (no profit, no loss)."
        return _make_item(
            "num_med_marked_price_profit", "Numerical Ability", "Medium", "Markup & Discount",
            f"A trader marks goods {m}% above cost price and then offers a {d}% discount. What is the net profit or loss percentage?",
            "", [], expl, rng, options_override=(opts, corr),
        )
    ans_pct = abs(diff)
    ans_str = f"{ans_pct}% {label}"
    opp = "loss" if label == "profit" else "profit"
    distractors = [f"{ans_pct}% {opp}", f"{abs(m - d)}% {label}", f"{ans_pct + 4}% {label}"]
    return _make_item(
        "num_med_marked_price_profit", "Numerical Ability", "Medium", "Markup & Discount",
        f"A trader marks goods {m}% above cost price and then offers a {d}% discount. What is the net profit or loss percentage?",
        ans_str, distractors,
        f"Assume CP = 100. MP = {100 + m}. SP = {100 + m} × ({100 - d}/100) = {sp_f.numerator}. Net result = {ans_pct}% {label}.",
        rng,
    )


def _num_med_ap_gp_sum(rng: random.Random) -> dict[str, Any]:
    if rng.choice([True, False]):
        a1 = rng.randint(2, 12)
        d = rng.randint(2, 7)
        n = rng.randint(8, 16)
        total = n * (2 * a1 + (n - 1) * d) // 2
        assert total * 2 == n * (2 * a1 + (n - 1) * d)
        seq = ", ".join(str(a1 + i * d) for i in range(4))
        q = f"Find the sum of the first {n} terms of the arithmetic progression {seq}, …"
        expl = f"Using S_n = n/2 × [2a + (n-1)d] with a={a1}, d={d}, n={n}: S_{n} = {n}/2 × [{2 * a1} + {(n - 1) * d}] = {total}."
        deltas = [-d, d, -n, n, -2 * d, 2 * d]
    else:
        a1 = rng.randint(2, 5)
        r = rng.choice([2, 3])
        n = 5 if r == 3 else rng.choice([5, 6, 7])
        total = a1 * (r ** n - 1) // (r - 1)
        seq = ", ".join(str(a1 * (r ** i)) for i in range(4))
        q = f"Find the sum of the first {n} terms of the geometric progression {seq}, …"
        expl = f"Using S_n = a(r^n - 1)/(r - 1) with a={a1}, r={r}, n={n}: S_{n} = {a1}({r ** n} - 1)/{r - 1} = {total}."
        deltas = [-a1, a1, -a1 * r, a1 * r, -10, 10]
    opts, corr = _build_numeric_options(total, rng, deltas=deltas, min_value=1)
    return _make_item("num_med_ap_gp_sum", "Numerical Ability", "Medium", "Progressions (AP/GP)", q, "", [], expl, rng, options_override=(opts, corr))


def _num_med_mensuration_pct_change(rng: random.Random) -> dict[str, Any]:
    l_pct, b_pct = rng.choice([(20, -10), (25, -20), (30, -20), (40, -25), (20, 10), (10, 20), (20, 20), (50, -20), (10, -10)])
    # Avoid 0% net? Allow only non-zero for clean percentage increase/decrease
    factor = Fraction(100 + l_pct, 100) * Fraction(100 + b_pct, 100) * 100
    assert factor.denominator == 1
    net = factor.numerator - 100
    if net == 0:
        l_pct, b_pct = 30, -20
        net = 4
    word = "increase" if net > 0 else "decrease"
    opp = "decrease" if net > 0 else "increase"
    ans_str = f"{abs(net)}% {word}"
    distractors = [f"{abs(net)}% {opp}", f"{abs(l_pct + b_pct)}% {word}" if abs(l_pct + b_pct) != abs(net) and (l_pct + b_pct) != 0 else f"{abs(net) + 2}% {word}", f"{abs(net) + 5}% {word}"]
    l_txt = f"increased by {l_pct}%" if l_pct > 0 else f"decreased by {abs(l_pct)}%"
    b_txt = f"increased by {b_pct}%" if b_pct > 0 else f"decreased by {abs(b_pct)}%"
    return _make_item(
        "num_med_mensuration_pct_change", "Numerical Ability", "Medium", "Mensuration",
        f"If the length of a rectangle is {l_txt} and its breadth is {b_txt}, what is the net percentage change in its area?",
        ans_str, distractors,
        f"Net % change = ({l_pct}) + ({b_pct}) + ({l_pct}×{b_pct})/100 = {net}%, i.e., a {abs(net)}% {word}.",
        rng,
    )


def _num_med_divisibility_remainder(rng: random.Random) -> dict[str, Any]:
    base = rng.randint(11, 29)
    exp = rng.randint(15, 45)
    mod = rng.choice([5, 6, 7, 8, 9, 11])
    while base % mod in (0, 1) or math.gcd(base, mod) != 1:
        base += 1
    ans = pow(base, exp, mod)
    assert 0 <= ans < mod
    opts, corr = _build_numeric_options(ans, rng, deltas=[1, -1, 2, -2, 3, -3, 4], min_value=0, max_value=mod - 1)
    return _make_item(
        "num_med_divisibility_remainder", "Numerical Ability", "Medium", "Remainders",
        f"What is the remainder when {base}^{exp} is divided by {mod}?",
        "", [], f"Reduce {base} mod {mod} to {base % mod}. Using modular exponentiation, ({base % mod})^{exp} ≡ {ans} (mod {mod}).",
        rng, options_override=(opts, corr),
    )


def _num_med_two_ratio_ages(rng: random.Random) -> dict[str, Any]:
    a, b, t, x, c, d = rng.choice([
        (3, 4, 6, 6, 4, 5),
        (4, 5, 6, 6, 5, 6),
        (2, 3, 5, 5, 3, 4),
        (3, 5, 8, 4, 5, 7),
        (5, 6, 4, 4, 6, 7),
        (3, 7, 6, 3, 5, 9),
    ])
    age_a, age_b = a * x, b * x
    assert Fraction(age_a, age_b) == Fraction(a, b)
    assert Fraction(age_a + t, age_b + t) == Fraction(c, d)
    ask_b = rng.choice([True, False])
    ans = age_b if ask_b else age_a
    who = "B" if ask_b else "A"
    opts, corr = _build_numeric_options(ans, rng, fmt=lambda v: f"{v} years", deltas=[-x, x, -t, t, -2, 2, -4, 4], min_value=1)
    return _make_item(
        "num_med_two_ratio_ages", "Numerical Ability", "Medium", "Ages",
        f"The present ages of A and B are in the ratio {a}:{b}. After {t} years, the ratio of their ages will be {c}:{d}. What is {who}'s present age?",
        "", [], f"Let ages be {a}x and {b}x. ({a}x+{t})/({b}x+{t}) = {c}/{d} gives x = {x}. Therefore A = {age_a} years and B = {age_b} years; {who} = {ans} years.",
        rng, options_override=(opts, corr),
    )


def _num_med_compound_proportion(rng: random.Random) -> dict[str, Any]:
    m1, d1, h1, w1, m2, h2, w2 = rng.choice([
        (12, 10, 6, 180, 15, 8, 240),
        (10, 12, 5, 150, 15, 6, 270),
        (8, 15, 6, 120, 12, 5, 180),
        (16, 9, 5, 240, 12, 6, 360),
        (20, 6, 8, 320, 16, 5, 240),
        (15, 8, 6, 360, 10, 9, 450),
    ])
    d2_f = Fraction(w2 * m1 * d1 * h1, w1 * m2 * h2)
    assert d2_f.denominator == 1
    d2 = d2_f.numerator
    opts, corr = _build_numeric_options(d2, rng, fmt=lambda x: f"{x} days", deltas=[-3, -2, -1, 1, 2, 3, 4], min_value=1)
    return _make_item(
        "num_med_compound_proportion", "Numerical Ability", "Medium", "Chain Rule",
        f"If {m1} workers working {h1} hours per day finish {w1} units in {d1} days, how many days will {m2} workers working {h2} hours per day take to finish {w2} units?",
        "", [], f"By chain rule, (M1×D1×H1)/W1 = (M2×D2×H2)/W2 ⇒ D2 = ({w2}×{m1}×{d1}×{h1}) / ({w1}×{m2}×{h2}) = {d2} days.",
        rng, options_override=(opts, corr),
    )


def _num_med_ci_si_diff_2yr(rng: random.Random) -> dict[str, Any]:
    r = rng.choice([5, 8, 10, 12, 15, 20])
    denom_sq = (Fraction(r, 100) ** 2).denominator
    p = denom_sq * rng.randint(10, 40) if denom_sq <= 625 else denom_sq * rng.randint(2, 6)
    diff_f = p * (Fraction(r, 100) ** 2)
    assert diff_f.denominator == 1
    diff = diff_f.numerator
    # Cross-check directly
    ci = p * (Fraction(100 + r, 100) ** 2 - 1)
    si = p * Fraction(2 * r, 100)
    assert ci - si == diff
    if rng.choice([True, False]):
        q = f"What is the difference between compound interest (compounded annually) and simple interest on {_fmt_rs(p)} for 2 years at {r}% per annum?"
        opts, corr = _build_numeric_options(diff, rng, fmt=_fmt_rs, deltas=[-10, 10, -20, 20, -5, 5, -diff // 4 or -5, diff // 4 or 5], min_value=1)
        expl = f"For 2 years, CI - SI = P(r/100)^2 = {p} × ({r}/100)^2 = {_fmt_rs(diff)}."
    else:
        q = f"The difference between 2-year compound interest (compounded annually) and simple interest at {r}% per annum is {_fmt_rs(diff)}. What is the principal?"
        opts, corr = _build_numeric_options(p, rng, fmt=_fmt_rs, deltas=[-500, 500, -1000, 1000, -200, 200, -250, 250], min_value=100)
        expl = f"P = (CI - SI) × (100/r)^2 = {diff} × (100/{r})^2 = {_fmt_rs(p)}."
    return _make_item("num_med_ci_si_diff_2yr", "Numerical Ability", "Medium", "CI vs SI", q, "", [], expl, rng, options_override=(opts, corr))


def _num_med_avg_speed_unequal_legs(rng: random.Random) -> dict[str, Any]:
    s1, s2, d1, d2, ans = rng.choice([
        (40, 60, 120, 120, 48),
        (30, 60, 60, 120, 45),
        (40, 80, 120, 80, 50),
        (30, 50, 90, 150, 40),
        (20, 60, 60, 180, 40),
        (45, 90, 90, 180, 67),  # placeholder verified below
    ])
    if ans == 67:
        s1, s2, d1, d2, ans = (45, 90, 90, 270, 72)
    total_time = Fraction(d1, s1) + Fraction(d2, s2)
    avg_f = Fraction(d1 + d2, 1) / total_time
    assert avg_f == Fraction(ans, 1), f"Expected {ans}, got {avg_f}"
    time_txt = str(total_time) if total_time.denominator == 1 else f"({total_time})"
    opts, corr = _build_numeric_options(ans, rng, fmt=lambda x: f"{x} km/h", deltas=[-4, -3, -2, 2, 3, 4, (s1 + s2) // 2 - ans], min_value=1)
    return _make_item(
        "num_med_avg_speed_unequal_legs", "Numerical Ability", "Medium", "Average Speed",
        f"A vehicle travels {d1} km at {s1} km/h and then {d2} km at {s2} km/h. What is its average speed for the entire journey?",
        "", [],
        f"Total distance = {d1}+{d2} = {d1 + d2} km. Total time = {d1}/{s1} + {d2}/{s2} = {total_time} hours. Average speed = {d1 + d2} / {time_txt} = {ans} km/h.",
        rng, options_override=(opts, corr),
    )


# ---------------------------------------------------------------------------
# Numerical Ability Templates — Hard (8)
# ---------------------------------------------------------------------------

def _num_hard_crt(rng: random.Random) -> dict[str, Any]:
    m1, m2, m3 = rng.choice([(3, 5, 7), (4, 5, 7), (3, 7, 11), (5, 7, 9), (4, 7, 9), (3, 5, 11), (5, 8, 9)])
    assert math.gcd(m1, m2) == 1 and math.gcd(m2, m3) == 1 and math.gcd(m1, m3) == 1
    mod_prod = m1 * m2 * m3
    n = rng.randint(40, mod_prod - 15)
    while n % m1 == 0 or n % m2 == 0 or n % m3 == 0:
        n += 1
    r1, r2, r3 = n % m1, n % m2, n % m3
    # Exhaustive verification that n is the UNIQUE smallest positive integer
    smallest = next(x for x in range(1, mod_prod + 1) if x % m1 == r1 and x % m2 == r2 and x % m3 == r3)
    assert smallest == n
    assert n % m1 == r1 and n % m2 == r2 and n % m3 == r3
    opts, corr = _build_numeric_options(
        n, rng, deltas=[-m1 * m2, m1 * m2, -m2 * m3, m2 * m3, -m1 * m3, m1 * m3, -15, 15, -21, 21],
        min_value=1, max_value=mod_prod - 1,
    )
    return _make_item(
        "num_hard_crt", "Numerical Ability", "Hard", "Chinese Remainder Theorem",
        f"A positive integer N leaves remainders {r1}, {r2}, and {r3} when divided by {m1}, {m2}, and {m3} respectively. What is the smallest possible value of N?",
        "", [],
        f"Solving N ≡ {r1} (mod {m1}), N ≡ {r2} (mod {m2}), N ≡ {r3} (mod {m3}) via CRT modulo {mod_prod} gives N = {n}. Check: {n} mod {m1} = {n % m1}, {n} mod {m2} = {n % m2}, {n} mod {m3} = {n % m3}.",
        rng, options_override=(opts, corr),
    )


def _num_hard_ci_si_diff_3yr(rng: random.Random) -> dict[str, Any]:
    r, mult = rng.choice([(10, 1000), (10, 2000), (10, 5000), (5, 8000), (5, 16000), (20, 1000), (20, 2500), (25, 3200)])
    p = mult
    ci_f = p * (Fraction(100 + r, 100) ** 3 - 1)
    si_f = p * Fraction(3 * r, 100)
    diff_f = ci_f - si_f
    formula_f = Fraction(p * r * r * (300 + r), 100 ** 3)
    assert diff_f == formula_f and diff_f.denominator == 1
    diff = diff_f.numerator
    opts, corr = _build_numeric_options(
        diff, rng, fmt=_fmt_rs, deltas=[-10, 10, -20, 20, -25, 25, -50, 50, -5, 5], min_value=1,
    )
    return _make_item(
        "num_hard_ci_si_diff_3yr", "Numerical Ability", "Hard", "Compound Interest (3-Year)",
        f"What is the exact difference between compound interest (compounded annually) and simple interest on {_fmt_rs(p)} for 3 years at {r}% per annum?",
        "", [],
        f"3-year CI - SI = P × r²(300+r) / 100³ = {p} × {r}²×{300 + r} / 1,000,000 = {_fmt_rs(diff)} (CI = {_fmt_rs(ci_f)}, SI = {_fmt_rs(si_f)}).",
        rng, options_override=(opts, corr),
    )


def _num_hard_alternating_pipes(rng: random.Random) -> dict[str, Any]:
    a, b = rng.choice([(12, 16), (10, 15), (12, 20), (8, 12), (9, 12), (6, 12)])
    # Simulate alternating 1-hour turns starting with pipe A until tank == 1
    filled = Fraction(0, 1)
    hours = 0
    while filled < 1:
        rate = Fraction(1, a) if hours % 2 == 0 else Fraction(1, b)
        if filled + rate >= 1:
            rem_time = (1 - filled) / rate
            total_f = Fraction(hours, 1) + rem_time
            break
        filled += rate
        hours += 1
    total_mins_f = total_f * 60
    assert total_mins_f.denominator == 1
    total_mins = total_mins_f.numerator
    h_part, m_part = divmod(total_mins, 60)
    ans_str = f"{h_part} h {m_part} min" if m_part else f"{h_part} hours"

    cycle_fill = Fraction(1, a) + Fraction(1, b)
    full_cycles = hours // 2
    cycle_hours = full_cycles * 2
    after_cycles = full_cycles * cycle_fill
    rem_after_cycles = Fraction(1, 1) - after_cycles
    assert after_cycles + rem_after_cycles == 1
    rem_mins_f = rem_time * 60
    assert rem_mins_f.denominator == 1
    rem_mins = rem_mins_f.numerator
    rem_h, rem_m = divmod(rem_mins, 60)
    if rem_h == 0:
        rem_dur_txt = f"{rem_m} min"
    elif rem_m == 0:
        rem_dur_txt = "1 hour" if rem_h == 1 else f"{rem_h} hours"
    else:
        rem_dur_txt = f"{rem_h} h {rem_m} min"
    cycle_word = "cycle" if full_cycles == 1 else "cycles"
    if hours % 2 == 0:
        assert total_f == Fraction(cycle_hours, 1) + rem_time
        rem_expl = (
            f"Pipe A fills at 1/{a}/h, taking ({rem_after_cycles}) ÷ (1/{a}) = "
            f"{rem_time} h ({rem_dur_txt})."
        )
    else:
        rem_for_b = rem_after_cycles - Fraction(1, a)
        assert total_f == Fraction(cycle_hours + 1, 1) + rem_time
        rem_expl = (
            f"In hour {cycle_hours + 1}, Pipe A fills 1/{a}, leaving {rem_for_b}. "
            f"Pipe B fills at 1/{b}/h, taking ({rem_for_b}) ÷ (1/{b}) = "
            f"{rem_time} h ({rem_dur_txt})."
        )

    def _fmt_hm(mins: int) -> str:
        hh, mm = divmod(mins, 60)
        return f"{hh} h {mm} min" if mm else f"{hh} hours"

    opts, corr = _build_numeric_options(
        total_mins, rng, fmt=_fmt_hm, deltas=[-30, 30, -15, 15, -45, 45, -60, 60], min_value=60,
    )
    return _make_item(
        "num_hard_alternating_pipes", "Numerical Ability", "Hard", "Pipes & Cisterns",
        f"Pipe A can fill a tank in {a} hours and Pipe B can fill it in {b} hours. If the pipes are opened alternately for 1 hour each starting with Pipe A, how long will it take to fill the tank?",
        "", [],
        f"In each 2-hour cycle, A+B fill 1/{a} + 1/{b} = {cycle_fill}. "
        f"After {full_cycles} full {cycle_word} ({cycle_hours} h), {after_cycles} is filled, leaving {rem_after_cycles}. "
        f"{rem_expl} Total = {ans_str}.",
        rng, options_override=(opts, corr),
    )


def _num_hard_prob_without_replacement(rng: random.Random) -> dict[str, Any]:
    r = rng.randint(3, 5)
    b = rng.randint(3, 5)
    g = rng.randint(2, 4)
    total = r + b + g
    mode = rng.choice(["all_diff", "at_least_one_red"])
    if mode == "all_diff":
        ans = Fraction(r * b * g, math.comb(total, 3))
        q = f"A box contains {r} red, {b} blue, and {g} green marbles. Three marbles are drawn at random without replacement. What is the probability that all three have different colors?"
        expl = f"Favorable = {r}×{b}×{g} = {r * b * g}. Total ways = C({total}, 3) = {math.comb(total, 3)}. Probability = {r * b * g}/{math.comb(total, 3)} = {ans.numerator}/{ans.denominator}."
        extra = [Fraction(r * b, math.comb(total, 2)), Fraction(r + b + g, math.comb(total, 3))]
    else:
        non_red = b + g
        ans = Fraction(1, 1) - Fraction(math.comb(non_red, 2), math.comb(total, 2))
        q = f"A box contains {r} red, {b} blue, and {g} green marbles. Two marbles are drawn at random without replacement. What is the probability that at least one marble is red?"
        expl = f"P(no red) = C({non_red}, 2) / C({total}, 2) = {math.comb(non_red, 2)}/{math.comb(total, 2)}. Therefore P(at least one red) = 1 - {Fraction(math.comb(non_red, 2), math.comb(total, 2))} = {ans.numerator}/{ans.denominator}."
        extra = [Fraction(math.comb(non_red, 2), math.comb(total, 2)), Fraction(r, total)]
    distractors = _fraction_distractors(ans, rng, extra)
    return _make_item("num_hard_prob_without_replacement", "Numerical Ability", "Hard", "Probability (No Replacement)", q, f"{ans.numerator}/{ans.denominator}", distractors, expl, rng)


def _num_hard_constrained_permutations(rng: random.Random) -> dict[str, Any]:
    n = rng.randint(5, 7)
    together = rng.choice([True, False])
    adj_count = math.factorial(n - 1) * 2
    if together:
        ans = adj_count
        q = f"In how many ways can {n} distinct people sit in a row if two specific people must always sit together?"
        expl = f"Treat the 2 people as one block: {n - 1}! arrangements of blocks × 2! internal orders = {math.factorial(n - 1)} × 2 = {ans}."
    else:
        ans = math.factorial(n) - adj_count
        q = f"In how many ways can {n} distinct people sit in a row if two specific people must never sit together?"
        expl = f"Total arrangements = {n}! = {math.factorial(n)}. Arrangements with the pair together = {n - 1}! × 2! = {adj_count}. Valid = {math.factorial(n)} - {adj_count} = {ans}."
    opts, corr = _build_numeric_options(
        ans, rng, deltas=[math.factorial(n - 1), -math.factorial(n - 1), math.factorial(n) - ans if together else adj_count - ans, -24, 24], min_value=1,
    )
    return _make_item("num_hard_constrained_permutations", "Numerical Ability", "Hard", "Constrained Permutations", q, "", [], expl, rng, options_override=(opts, corr))


def _num_hard_circular_track_meeting(rng: random.Random) -> dict[str, Any]:
    length, s1, s2, s3 = rng.choice([
        (600, 5, 6, 10),
        (1200, 8, 10, 12),
        (400, 4, 5, 8),
        (900, 6, 9, 10),
        (1200, 6, 8, 15),
        (600, 4, 6, 12),
    ])
    t1 = Fraction(length, s1)
    t2 = Fraction(length, s2)
    t3 = Fraction(length, s3)
    assert t1.denominator == 1 and t2.denominator == 1 and t3.denominator == 1
    ans = math.lcm(t1.numerator, t2.numerator, t3.numerator)
    assert ans % t1.numerator == 0 and ans % t2.numerator == 0 and ans % t3.numerator == 0
    opts, corr = _build_numeric_options(
        ans, rng, fmt=lambda x: f"{x} seconds",
        deltas=[-t1.numerator, t1.numerator, -t2.numerator, t2.numerator, -60, 60, ans], min_value=max(t1.numerator, t2.numerator),
    )
    return _make_item(
        "num_hard_circular_track_meeting", "Numerical Ability", "Hard", "Circular Track",
        f"Three runners start together from the same point running in the same direction on a {length} m circular track at speeds of {s1} m/s, {s2} m/s, and {s3} m/s. After how many seconds will all three meet at the starting point for the first time?",
        "", [],
        f"Lap times are {length}/{s1}={t1} s, {length}/{s2}={t2} s, and {length}/{s3}={t3} s. They meet at the start after LCM({t1}, {t2}, {t3}) = {ans} seconds.",
        rng, options_override=(opts, corr),
    )


def _num_hard_repeated_mixture(rng: random.Random) -> dict[str, Any]:
    vol, drawn, k = rng.choice([
        (40, 8, 2), (50, 10, 2), (60, 15, 2), (80, 16, 2),
        (100, 20, 2), (100, 20, 3), (80, 20, 2), (64, 16, 2),
    ])
    rem_f = vol * (Fraction(vol - drawn, vol) ** k)
    assert rem_f.denominator in (1, 2, 4, 5, 10, 25, 50, 100)
    ans_str = f"{_fmt_num(rem_f)} L"
    # Build distinct clean distractors
    linear_wrong = vol - k * drawn
    distractor_vals = [Fraction(linear_wrong, 1), rem_f + Fraction(2, 1), rem_f - Fraction(2, 1), rem_f + Fraction(4, 1), rem_f - Fraction(4, 1)]
    distractors: list[str] = []
    seen = {ans_str}
    for dv in distractor_vals:
        if dv > 0:
            s = f"{_fmt_num(dv)} L"
            if s not in seen:
                seen.add(s)
                distractors.append(s)
        if len(distractors) == 3:
            break
    times_txt = "twice" if k == 2 else f"{k} times"
    return _make_item(
        "num_hard_repeated_mixture", "Numerical Ability", "Hard", "Repeated Mixture Replacement",
        f"A vessel contains {vol} L of pure milk. {drawn} L is drawn out and replaced with water, and this process is repeated {k - 1} more time{'s' if k - 1 > 1 else ''} ({k} operations in total). How much pure milk remains in the vessel?",
        ans_str, distractors,
        f"Remaining milk = V × ((V - x)/V)^n = {vol} × (({vol}-{drawn})/{vol})^{k} = {ans_str} (process performed {times_txt}).",
        rng,
    )


def _num_hard_boat_quadratic(rng: random.Random) -> dict[str, Any]:
    u, v, t_up, t_down = rng.choice([
        (10, 2, 3, 2),
        (12, 4, 2, 1),
        (15, 5, 2, 1),
        (9, 3, 4, 2),
        (14, 2, 4, 3),
        (16, 4, 5, 3),
    ])
    # Choose distance so d = lcm(u-v, u+v) -> exact integer round trip time
    d = math.lcm(u - v, u + v)
    total_t = Fraction(d, u - v) + Fraction(d, u + v)
    assert total_t.denominator == 1
    T = total_t.numerator
    assert Fraction(d, u - v) + Fraction(d, u + v) == T
    opts, corr = _build_numeric_options(u, rng, fmt=lambda x: f"{x} km/h", deltas=[-3, -2, -1, 1, 2, 3, 4], min_value=v + 1)
    return _make_item(
        "num_hard_boat_quadratic", "Numerical Ability", "Hard", "Boats & Streams (Quadratic)",
        f"A boat travels {d} km upstream and returns {d} km downstream in a total of {T} hours. If the speed of the stream is {v} km/h, what is the speed of the boat in still water?",
        "", [],
        f"Let boat speed = u km/h. Solving {d}/(u-{v}) + {d}/(u+{v}) = {T} yields the unique valid root u = {u} km/h (upstream {d}/{u - v} h + downstream {d}/{u + v} h = {T} h).",
        rng, options_override=(opts, corr),
    )


# ---------------------------------------------------------------------------
# Logical Reasoning Templates — Easy (8)
# ---------------------------------------------------------------------------

def _log_easy_series_basic(rng: random.Random) -> dict[str, Any]:
    kind = rng.choice(["arith", "square", "cube"])
    if kind == "arith":
        a = rng.randint(3, 18)
        d = rng.randint(3, 9)
        terms = [a + i * d for i in range(6)]
        ans = terms[-1]
        shown = ", ".join(str(x) for x in terms[:-1])
        expl = f"Constant difference +{d}: {terms[-2]} + {d} = {ans}."
    elif kind == "square":
        start = rng.randint(2, 7)
        offset = rng.choice([0, 1, -1])
        terms = [(start + i) ** 2 + offset for i in range(6)]
        ans = terms[-1]
        shown = ", ".join(str(x) for x in terms[:-1])
        expl = f"Pattern is n²{'+' + str(offset) if offset > 0 else (str(offset) if offset < 0 else '')} for n={start}..{start + 5}, so next term = {start + 5}²{'+' + str(offset) if offset > 0 else (str(offset) if offset < 0 else '')} = {ans}."
    else:
        start = rng.randint(1, 3)
        terms = [(start + i) ** 3 for i in range(5)]
        ans = terms[-1]
        shown = ", ".join(str(x) for x in terms[:-1])
        expl = f"Consecutive cubes: {start}³ to {start + 4}³, so next term = {start + 4}³ = {ans}."
    opts, corr = _build_numeric_options(ans, rng, deltas=[-4, -2, -1, 1, 2, 4, 6, -6], min_value=1)
    return _make_item(
        "log_easy_series_basic", "Logical Reasoning", "Easy", "Number Series",
        f"What number comes next in the series: {shown}, ?",
        "", [], expl, rng, options_override=(opts, corr),
    )


def _log_easy_uniform_shift_code(rng: random.Random) -> dict[str, Any]:
    word1, word2 = rng.sample(_WORD_POOL_4, 2)
    shift = rng.randint(1, 5)
    c1, c2 = _shift_word(word1, shift), _shift_word(word2, shift)
    distractors = [_shift_word(word2, shift + 1), _shift_word(word2, shift - 1), _shift_word(word2, shift + 2)]
    return _make_item(
        "log_easy_uniform_shift_code", "Logical Reasoning", "Easy", "Coding-Decoding",
        f"In a certain code, {word1} is written as {c1}. Using the same rule, how is {word2} written?",
        c2, distractors,
        f"Every letter shifts forward by +{shift} in the alphabet, so {word2} becomes {c2}.",
        rng,
    )


def _log_easy_single_turn_direction(rng: random.Random) -> dict[str, Any]:
    start = rng.choice(_COMPASS_DIRS)
    turn = rng.choice(["left", "right", "opposite"])
    ans = _turn_dir(start, turn)
    turn_phrase = f"90° to his {turn}" if turn in ("left", "right") else "180° around"
    distractors = [d for d in _COMPASS_DIRS if d != ans]
    return _make_item(
        "log_easy_single_turn_direction", "Logical Reasoning", "Easy", "Direction Sense",
        f"A person is facing {start}. If he turns {turn_phrase}, which direction is he facing now?",
        ans, distractors,
        f"Turning {turn_phrase} from {start} points directly toward {ans}.",
        rng,
    )


def _log_easy_linear_rank(rng: random.Random) -> dict[str, Any]:
    top = rng.randint(5, 22)
    bottom = rng.randint(5, 22)
    total = top + bottom - 1
    opts, corr = _build_numeric_options(total, rng, deltas=[-2, -1, 1, 2, 3], min_value=max(top, bottom))
    return _make_item(
        "log_easy_linear_rank", "Logical Reasoning", "Easy", "Ranking",
        f"In a single row of students, Meera ranks {top}th from the top and {bottom}th from the bottom. How many students are in the row?",
        "", [], f"Total students = {top} + {bottom} - 1 = {total} (subtract 1 so Meera is not counted twice).",
        rng, options_override=(opts, corr),
    )


def _log_easy_odd_one_out_number(rng: random.Random) -> dict[str, Any]:
    squares = [k * k for k in rng.sample(range(3, 14), 3)]
    odd = rng.choice([n for n in range(10, 170) if int(math.isqrt(n)) ** 2 != n])
    assert sum(1 for x in squares + [odd] if int(math.isqrt(x)) ** 2 != x) == 1
    return _make_item(
        "log_easy_odd_one_out_number", "Logical Reasoning", "Easy", "Odd One Out",
        "Which of the following numbers is the odd one out based on perfect squares?",
        str(odd), [str(x) for x in squares],
        f"{', '.join(str(x) for x in squares)} are all perfect squares, whereas {odd} is not a perfect square.",
        rng,
    )


def _log_easy_clock_hour_shift(rng: random.Random) -> dict[str, Any]:
    start_h = rng.randint(1, 12)
    add_h = rng.randint(3, 11)
    if add_h == 12:
        add_h = 11
    end_h = ((start_h - 1 + add_h) % 12) + 1
    ans_str = f"{end_h} o'clock"
    distractor_hs = []
    for delta in (1, -1, 2, -2, 3):
        cand = ((end_h - 1 + delta) % 12) + 1
        if cand != end_h and cand not in distractor_hs:
            distractor_hs.append(cand)
        if len(distractor_hs) == 3:
            break
    return _make_item(
        "log_easy_clock_hour_shift", "Logical Reasoning", "Easy", "Clocks",
        f"A standard 12-hour analog clock currently shows {start_h} o'clock. What hour will it show after {add_h} hours?",
        ans_str, [f"{h} o'clock" for h in distractor_hs],
        f"Adding {add_h} hours to {start_h} on a 12-hour clock gives {end_h} o'clock.",
        rng,
    )


def _log_easy_simple_set_count(rng: random.Random) -> dict[str, Any]:
    both = rng.randint(4, 15)
    a_only = rng.randint(8, 25)
    b_only = rng.randint(8, 25)
    na, nb = a_only + both, b_only + both
    union = na + nb - both
    assert union == a_only + b_only + both
    opts, corr = _build_numeric_options(union, rng, deltas=[both, -both, -4, 4, -2, 2], min_value=max(na, nb))
    return _make_item(
        "log_easy_simple_set_count", "Logical Reasoning", "Easy", "Venn Diagrams",
        f"In a survey, {na} people like coffee, {nb} like tea, and {both} like both. How many people like at least one of the two drinks?",
        "", [], f"n(A ∪ B) = {na} + {nb} - {both} = {union}.",
        rng, options_override=(opts, corr),
    )


def _log_easy_letter_pos_sum(rng: random.Random) -> dict[str, Any]:
    word = rng.choice(_WORD_POOL_4)
    total = sum(ord(ch) - 64 for ch in word)
    breakdown = " + ".join(f"{ch}({ord(ch) - 64})" for ch in word)
    opts, corr = _build_numeric_options(total, rng, deltas=[-4, -2, -1, 1, 2, 4, 5], min_value=4)
    return _make_item(
        "log_easy_letter_pos_sum", "Logical Reasoning", "Easy", "Alphanumeric Coding",
        f"If A = 1, B = 2, …, Z = 26, what is the sum of the letter values of the word \"{word}\"?",
        "", [], f"{breakdown} = {total}.",
        rng, options_override=(opts, corr),
    )


# ---------------------------------------------------------------------------
# Logical Reasoning Templates — Medium (12)
# ---------------------------------------------------------------------------

def _log_med_second_diff_series(rng: random.Random) -> dict[str, Any]:
    a = rng.randint(2, 12)
    d0 = rng.randint(2, 7)
    step = rng.choice([2, 3])
    terms = [a]
    for i in range(5):
        terms.append(terms[-1] + d0 + i * step)
    shown = ", ".join(str(x) for x in terms[:-1])
    ans = terms[-1]
    diffs = [terms[i + 1] - terms[i] for i in range(len(terms) - 1)]
    assert [diffs[i + 1] - diffs[i] for i in range(len(diffs) - 1)] == [step] * (len(diffs) - 1)
    opts, corr = _build_numeric_options(ans, rng, deltas=[-step, step, -2, 2, -4, 4, -diffs[-1] + diffs[-2]], min_value=1)
    return _make_item(
        "log_med_second_diff_series", "Logical Reasoning", "Medium", "Number Series",
        f"Find the next number in the series: {shown}, ?",
        "", [], f"Consecutive differences are {', '.join(str(d) for d in diffs)} (increasing by +{step}). Thus {terms[-2]} + {diffs[-1]} = {ans}.",
        rng, options_override=(opts, corr),
    )


def _log_med_2d_coord_direction(rng: random.Random) -> dict[str, Any]:
    start_dir = rng.choice(_COMPASS_DIRS)
    t1 = rng.choice(["right", "left"])
    t2 = rng.choice(["right", "left"])
    dir1 = start_dir
    dir2 = _turn_dir(dir1, t1)
    dir3 = _turn_dir(dir2, t2)
    while True:
        d1 = rng.randint(6, 15)
        d2 = rng.randint(4, 12)
        d3 = rng.randint(3, 10)
        x, y = 0, 0
        for d, dist in ((dir1, d1), (dir2, d2), (dir3, d3)):
            vx, vy = _DIR_VECTORS[d]
            x += vx * dist
            y += vy * dist
        if x != 0 and y != 0:
            break
    quad = _quadrant(x, y)
    all_quads = ["North-East", "North-West", "South-East", "South-West"]
    distractors = [q for q in all_quads if q != quad]
    return _make_item(
        "log_med_2d_coord_direction", "Logical Reasoning", "Medium", "Direction Sense",
        f"A hiker walks {d1} m {dir1}, turns 90° {t1} and walks {d2} m, then turns 90° {t2} and walks {d3} m. In which direction is the hiker's final position relative to the starting point?",
        quad, distractors,
        f"Tracking coordinates (East=+x, North=+y): move {d1} m {dir1}, {d2} m {dir2}, {d3} m {dir3} → final coordinate ({x:+d}, {y:+d}), which lies {quad} of the start.",
        rng,
    )


def _log_med_pos_weighted_code(rng: random.Random) -> dict[str, Any]:
    word1, word2 = rng.sample(_WORD_POOL_4, 2)
    w = rng.choice([2, 3])
    val1 = sum((i + 1) * (ord(ch) - 64) for i, ch in enumerate(word1))
    val2 = sum((i + 1) * (ord(ch) - 64) for i, ch in enumerate(word2))
    # Simpler explicit weighted rule with factor w so student solves cleanly
    val1_w = w * sum(ord(ch) - 64 for ch in word1)
    val2_w = w * sum(ord(ch) - 64 for ch in word2)
    if rng.choice([True, False]):
        ans = val2_w
        q = f"If A = 1, …, Z = 26 and each word is coded as {w} times the sum of its letter positions (so {word1} = {val1_w}), what is the code for {word2}?"
        expl = f"Sum for {word2} = {'+'.join(str(ord(c) - 64) for c in word2)} = {val2_w // w}. Multiply by {w} → {ans}."
    else:
        ans = val2
        q = f"If A = 1, …, Z = 26 and each letter's value is multiplied by its 1-based position in the word (e.g., {word1} = {val1}), what is the code for {word2}?"
        parts = [f"{i + 1}×{ord(c) - 64}" for i, c in enumerate(word2)]
        expl = f"Code({word2}) = {' + '.join(parts)} = {ans}."
    opts, corr = _build_numeric_options(ans, rng, deltas=[-w, w, -6, 6, -10, 10, -4, 4], min_value=1)
    return _make_item("log_med_pos_weighted_code", "Logical Reasoning", "Medium", "Coding-Decoding", q, "", [], expl, rng, options_override=(opts, corr))


def _log_med_calendar_shift(rng: random.Random) -> dict[str, Any]:
    # 2023 is a fixed non-leap year (Jan 1 = Sunday)
    base = datetime.date(2023, 1, 1)
    start_day_offset = rng.randint(0, 60)
    shift_days = rng.randint(25, 110)
    d1 = base + datetime.timedelta(days=start_day_offset)
    d2 = d1 + datetime.timedelta(days=shift_days)
    w1, w2 = d1.strftime("%A"), d2.strftime("%A")
    rem = shift_days % 7
    assert _WEEKDAYS[(_WEEKDAYS.index(w1) + rem) % 7] == w2
    other_days = [d for d in _WEEKDAYS if d != w2]
    distractors = rng.sample(other_days, 3)
    return _make_item(
        "log_med_calendar_shift", "Logical Reasoning", "Medium", "Calendar",
        f"In a non-leap year, if {d1.strftime('%B %d')} falls on a {w1}, what day of the week is {d2.strftime('%B %d')} of the same year?",
        w2, distractors,
        f"From {d1.strftime('%B %d')} to {d2.strftime('%B %d')} is {shift_days} days. {shift_days} mod 7 = {rem} odd days. Counting {rem} days past {w1} gives {w2}.",
        rng,
    )


def _log_med_clock_angle(rng: random.Random) -> dict[str, Any]:
    h = rng.randint(1, 11)
    m = rng.choice([10, 20, 30, 40, 50, 12, 24, 36, 48])
    angle_f = abs(Fraction(30 * h, 1) - Fraction(11 * m, 2))
    angle_f = min(angle_f, Fraction(360, 1) - angle_f)
    assert angle_f.denominator == 1
    ans = angle_f.numerator
    opts, corr = _build_numeric_options(ans, rng, fmt=lambda x: f"{x}°", deltas=[-15, 15, -10, 10, -5, 5, -30, 30], min_value=0, max_value=180)
    return _make_item(
        "log_med_clock_angle", "Logical Reasoning", "Medium", "Clocks",
        f"What is the smaller angle between the hour hand and the minute hand of a clock at {h}:{m:02d}?",
        "", [],
        f"Angle = |30H - 5.5M| = |{30 * h} - {Fraction(11 * m, 2)}|; taking the smaller angle between the hands gives {ans}°.",
        rng, options_override=(opts, corr),
    )


def _log_med_2set_venn(rng: random.Random) -> dict[str, Any]:
    only_a = rng.randint(10, 30)
    only_b = rng.randint(10, 30)
    both = rng.randint(5, 20)
    neither = rng.randint(4, 15)
    total = only_a + only_b + both + neither
    na, nb = only_a + both, only_b + both
    assert na + nb - both + neither == total
    opts, corr = _build_numeric_options(only_a, rng, deltas=[-5, 5, -3, 3, both, -both, only_b - only_a], min_value=1, max_value=total - 1)
    return _make_item(
        "log_med_2set_venn", "Logical Reasoning", "Medium", "Venn Diagrams",
        f"In a group of {total} students, {na} speak Hindi, {nb} speak English, and {neither} speak neither. How many students speak ONLY Hindi?",
        "", [],
        f"At least one = {total} - {neither} = {total - neither}. Both = {na} + {nb} - {total - neither} = {both}. Only Hindi = {na} - {both} = {only_a}.",
        rng, options_override=(opts, corr),
    )


def _log_med_coded_symbol_arith(rng: random.Random) -> dict[str, Any]:
    op_map = {"P": "+", "Q": "-", "R": "*", "S": "/"}
    b = rng.randint(2, 6)
    q_val = rng.randint(3, 9)
    a = b * q_val
    c = rng.randint(2, 8)
    d = rng.randint(3, 9)
    e = rng.randint(1, 7)
    tokens = [a, "S", b, "P", c, "R", d, "Q", e]
    res = _eval_coded_expr(tokens, op_map)
    assert res.denominator == 1
    ans = res.numerator
    expr_str = f"{a} S {b} P {c} R {d} Q {e}"
    opts, corr = _build_numeric_options(ans, rng, deltas=[-c, c, -d, d, -2, 2, -5, 5], min_value=1)
    return _make_item(
        "log_med_coded_symbol_arith", "Logical Reasoning", "Medium", "Coded Arithmetic",
        f"If P means +, Q means -, R means ×, and S means ÷, evaluate: {expr_str} (following standard BODMAS precedence).",
        "", [],
        f"Substituting gives {a} ÷ {b} + {c} × {d} - {e} = {q_val} + {c * d} - {e} = {ans}.",
        rng, options_override=(opts, corr),
    )


def _log_med_ratio_age_rank(rng: random.Random) -> dict[str, Any]:
    a, b, c = rng.sample(_NAMES, 3)
    ratio_pool = [(2, 3), (3, 4), (3, 5), (4, 5), (2, 5), (5, 4), (3, 2), (4, 3)]
    p, q_r = rng.choice(ratio_pool)
    r, s = rng.choice([pair for pair in ratio_pool if pair[0] != q_r])
    lcm_b = math.lcm(q_r, r)
    ra = p * (lcm_b // q_r)
    rb = lcm_b
    rc = s * (lcm_b // r)
    g = math.gcd(ra, rb, rc)
    ra, rb, rc = ra // g, rb // g, rc // g
    assert Fraction(ra, rb) == Fraction(p, q_r)
    assert Fraction(rb, rc) == Fraction(r, s)
    k = rng.randint(4, 15)
    sa, sb, sc = ra * k, rb * k, rc * k
    total = sa + sb + sc
    shares = ((a, sa), (b, sb), (c, sc))
    if rng.choice([True, False]) and len({sa, sb, sc}) >= 2:
        (n1, v1), (n2, v2) = rng.sample([pair for pair in shares], 2)
        while v1 == v2:
            (n1, v1), (n2, v2) = rng.sample([pair for pair in shares], 2)
        hi_name, lo_name = (n1, n2) if v1 > v2 else (n2, n1)
        ans = abs(v1 - v2)
        q = (
            f"{a}, {b}, and {c} share {total} points in a quiz such that {a}:{b} = {p}:{q_r} "
            f"and {b}:{c} = {r}:{s}. How many more points did {hi_name} earn than {lo_name}?"
        )
        tail = f"Difference ({hi_name} - {lo_name}) = {max(v1, v2)} - {min(v1, v2)} = {ans} points."
    else:
        target_name, ans = rng.choice(shares)
        q = (
            f"{a}, {b}, and {c} share {total} points in a quiz such that {a}:{b} = {p}:{q_r} "
            f"and {b}:{c} = {r}:{s}. How many points did {target_name} earn?"
        )
        tail = f"{target_name}'s share = {ans} points."
    expl = (
        f"Chaining {a}:{b} = {p}:{q_r} and {b}:{c} = {r}:{s} (LCM of {b} terms = {lcm_b}) gives "
        f"{a}:{b}:{c} = {ra}:{rb}:{rc}. Total parts = {ra + rb + rc}, so 1 part = {total}/{ra + rb + rc} = {k}. "
        f"Shares: {a}={sa}, {b}={sb}, {c}={sc}. {tail}"
    )
    opts, corr = _build_numeric_options(ans, rng, deltas=[-k, k, -2 * k, 2 * k, -4, 4, -2, 2], min_value=1, max_value=total - 1)
    return _make_item(
        "log_med_ratio_age_rank", "Logical Reasoning", "Medium", "Ratio Puzzle",
        q, "", [], expl, rng, options_override=(opts, corr),
    )


def _log_med_missing_grid_num(rng: random.Random) -> dict[str, Any]:
    a = rng.randint(2, 5)
    b = rng.randint(2, 4)
    while b == a:
        b = rng.randint(2, 4)
    while True:
        c1_1, c2_1 = rng.randint(2, 9), rng.randint(2, 9)
        c1_2, c2_2 = rng.randint(2, 9), rng.randint(2, 9)
        det = c1_1 * c2_2 - c2_1 * c1_2
        if det == 0 or c1_1 == c1_2 or c2_1 == c2_2:
            continue
        c3_1 = a * c1_1 + b * c2_1
        c3_2 = a * c1_2 + b * c2_2
        # Rule out alternate integer rules k*Col1 + Col2 + c or Col1 + k*Col2 + c on Rows 1 & 2.
        if ((c3_1 - c2_1) - (c3_2 - c2_2)) % (c1_1 - c1_2) == 0:
            continue
        if ((c3_1 - c1_1) - (c3_2 - c1_2)) % (c2_1 - c2_2) == 0:
            continue
        break
    while True:
        c1_3, c2_3 = rng.randint(2, 9), rng.randint(2, 9)
        if (c1_3, c2_3) not in ((c1_1, c2_1), (c1_2, c2_2)):
            break
    c3_3 = a * c1_3 + b * c2_3
    det = c1_1 * c2_2 - c2_1 * c1_2
    assert det != 0
    sol_a = Fraction(c3_1 * c2_2 - c2_1 * c3_2, det)
    sol_b = Fraction(c1_1 * c3_2 - c3_1 * c1_2, det)
    assert sol_a == a and sol_b == b
    assert a * c1_3 + b * c2_3 == c3_3
    ans = c3_3
    grid = (
        f"Row 1: {c1_1}, {c2_1}, {c3_1} | "
        f"Row 2: {c1_2}, {c2_2}, {c3_2} | "
        f"Row 3: {c1_3}, {c2_3}, ?"
    )
    opts, corr = _build_numeric_options(ans, rng, deltas=[-a, a, -b, b, -2, 2, -4, 4], min_value=1)
    return _make_item(
        "log_med_missing_grid_num", "Logical Reasoning", "Medium", "Missing Number Matrix",
        f"Find the missing number following the same linear rule (Col3 = a×Col1 + b×Col2): {grid}",
        "", [],
        f"Solving {c1_1}a + {c2_1}b = {c3_1} and {c1_2}a + {c2_2}b = {c3_2} (det = {det} ≠ 0) uniquely gives a = {a}, b = {b}. Row 3: {a}×{c1_3} + {b}×{c2_3} = {ans}.",
        rng, options_override=(opts, corr),
    )


def _log_med_step_shift_word_code(rng: random.Random) -> dict[str, Any]:
    word1, word2, target = rng.sample(_WORD_POOL_4, 3)

    def encode(w: str) -> str:
        return "".join(chr((ord(ch) - 65 + (i + 1)) % 26 + 65) for i, ch in enumerate(w))

    c1, c2, ans = encode(word1), encode(word2), encode(target)
    wrong1 = _shift_word(target, 1)
    wrong2 = "".join(chr((ord(ch) - 65 + (i + 2)) % 26 + 65) for i, ch in enumerate(target))
    wrong3 = "".join(chr((ord(ch) - 65 + i) % 26 + 65) for i, ch in enumerate(target))
    distractors = [wrong1, wrong2, wrong3]
    if len({ans} | set(distractors)) < 4:
        distractors = [_shift_word(target, 2), _shift_word(target, 3), _shift_word(target, 4)]
    assert len({ans} | set(distractors)) == 4
    return _make_item(
        "log_med_step_shift_word_code", "Logical Reasoning", "Medium", "Coding-Decoding",
        f"In a certain code language, {word1} is written as {c1} and {word2} is written as {c2}. Using the same pattern, how is {target} written?",
        ans, distractors,
        f"Each letter shifts forward by its 1-based position (+1, +2, +3, +4): {word1} → {c1} and {word2} → {c2}. Applying +1, +2, +3, +4 to {target} yields {ans}.",
        rng,
    )


def _log_med_queue_overlap(rng: random.Random) -> dict[str, Any]:
    a_left = rng.randint(6, 18)
    b_right = rng.randint(6, 18)
    gap = rng.randint(2, 7)
    # Swap-rank formulation: A starts at a_left, B starts at b_right, swap -> A is at a_new
    a_new = a_left + gap + 1
    total = a_new + b_right - 1
    assert total == a_left + gap + b_right
    opts, corr = _build_numeric_options(total, rng, deltas=[-2, -1, 1, 2, -gap, gap], min_value=max(a_new, b_right))
    return _make_item(
        "log_med_queue_overlap", "Logical Reasoning", "Medium", "Ranking & Queues",
        f"In a row facing north, A is {a_left}th from the left and B is {b_right}th from the right. After swapping seats, A becomes {a_new}th from the left. How many people are in the row?",
        "", [],
        f"A's new seat ({a_new}th from left) is B's original seat ({b_right}th from right). Total = {a_new} + {b_right} - 1 = {total}.",
        rng, options_override=(opts, corr),
    )


def _log_med_speed_rank_order(rng: random.Random) -> dict[str, Any]:
    runners = rng.sample(_NAMES, 5)
    speed_pool = [Fraction(v, 2) for v in range(8, 21)]  # 4.0 to 10.0 m/s in 0.5 steps
    time_pool = [16, 18, 20, 22, 24, 26, 28, 30, 32, 36, 40]
    while True:
        speeds = rng.sample(speed_pool, 5)
        times = rng.sample(time_pool, 5)
        dists = [int(sp * t) for sp, t in zip(speeds, times)]
        assert all(Fraction(d, t) == sp for d, t, sp in zip(dists, times, speeds))
        if len(set(dists)) == 5:
            speed_order = [n for n, _, _, _ in sorted(zip(runners, dists, times, speeds), key=lambda x: x[3], reverse=True)]
            dist_order = [n for n, _, _, _ in sorted(zip(runners, dists, times, speeds), key=lambda x: x[1], reverse=True)]
            time_order = [n for n, _, _, _ in sorted(zip(runners, dists, times, speeds), key=lambda x: x[2])]
            if speed_order != dist_order and speed_order != time_order:
                break
    paired = list(zip(runners, dists, times, speeds))
    rng.shuffle(paired)
    ordered = sorted(paired, key=lambda x: x[3], reverse=True)
    pos = rng.choice([0, 1, 2, 4])
    rank_label = ("fastest", "2nd fastest", "3rd fastest", "4th fastest", "slowest")[pos]
    ans = ordered[pos][0]
    clues = ", ".join(f"{name} ({d} m in {t} s)" for name, d, t, _ in paired)
    distractors = [name for name, _, _, _ in ordered if name != ans][:3]
    summary = " > ".join(f"{n} ({d}/{t} = {_fmt_num(sp)} m/s)" for n, d, t, sp in ordered)
    return _make_item(
        "log_med_speed_rank_order", "Logical Reasoning", "Medium", "Ordering & Speed",
        f"Five runners covered the following distances and times: {clues}. Ranked by average speed, who was the {rank_label}?",
        ans, distractors,
        f"Average speeds (distance ÷ time): {summary}. Hence {ans} was the {rank_label}.",
        rng,
    )


# ---------------------------------------------------------------------------
# Logical Reasoning Templates — Hard (6)
# ---------------------------------------------------------------------------

def _log_hard_3set_venn(rng: random.Random) -> dict[str, Any]:
    only_a = rng.randint(5, 14)
    only_b = rng.randint(5, 14)
    only_c = rng.randint(5, 14)
    ab_only = rng.randint(2, 7)
    bc_only = rng.randint(2, 7)
    ac_only = rng.randint(2, 7)
    abc = rng.randint(1, 5)
    none_val = rng.randint(3, 12)
    total = only_a + only_b + only_c + ab_only + bc_only + ac_only + abc + none_val
    nA = only_a + ab_only + ac_only + abc
    nB = only_b + ab_only + bc_only + abc
    nC = only_c + ac_only + bc_only + abc
    nAB, nBC, nAC = ab_only + abc, bc_only + abc, ac_only + abc
    union = nA + nB + nC - nAB - nBC - nAC + abc
    assert total - union == none_val
    exactly_one = only_a + only_b + only_c
    if rng.choice([True, False]):
        ans = none_val
        q = (
            f"In a survey of {total} students, {nA} read A, {nB} read B, and {nC} read C. "
            f"{nAB} read A and B, {nBC} read B and C, {nAC} read A and C, and {abc} read all three. "
            f"How many students read NONE of the three?"
        )
        expl = f"By inclusion-exclusion, |A∪B∪C| = ({nA}+{nB}+{nC}) - ({nAB}+{nBC}+{nAC}) + {abc} = {union}. None = {total} - {union} = {none_val}."
    else:
        ans = exactly_one
        q = (
            f"In a survey of {total} students, {nA} read A, {nB} read B, and {nC} read C. "
            f"{nAB} read A and B, {nBC} read B and C, {nAC} read A and C, and {abc} read all three. "
            f"How many students read EXACTLY ONE of the three?"
        )
        expl = f"Only A={only_a}, Only B={only_b}, Only C={only_c} (using pairwise-only values {ab_only}, {bc_only}, {ac_only} and triple={abc}). Total exactly one = {only_a}+{only_b}+{only_c} = {exactly_one}."
    opts, corr = _build_numeric_options(ans, rng, deltas=[-5, -3, -2, 2, 3, 5, 7], min_value=1, max_value=total - 1)
    return _make_item("log_hard_3set_venn", "Logical Reasoning", "Hard", "3-Set Venn Diagram", q, "", [], expl, rng, options_override=(opts, corr))


def _log_hard_2d_pythagorean_quadrant(rng: random.Random) -> dict[str, Any]:
    leg_a, leg_b, hyp = rng.choice([(3, 4, 5), (5, 12, 13), (8, 15, 17), (7, 24, 25)])
    scale = rng.choice([1, 2]) if hyp <= 13 else 1
    dx_mag, dy_mag, dist = leg_a * scale, leg_b * scale, hyp * scale
    sx, sy = rng.choice([1, -1]), rng.choice([1, -1])
    target_x, target_y = sx * dx_mag, sy * dy_mag
    # Build 3-step axis walk summing exactly to (target_x, target_y)
    extra = rng.randint(4, 10)
    ew1 = "East" if sx > 0 else "West"
    ew_opp = "West" if sx > 0 else "East"
    ns1 = "North" if sy > 0 else "South"
    steps = [(dx_mag + extra, ew1), (dy_mag, ns1), (extra, ew_opp)]
    x, y = 0, 0
    for amt, d in steps:
        vx, vy = _DIR_VECTORS[d]
        x += vx * amt
        y += vy * amt
    assert (x, y) == (target_x, target_y) and x * x + y * y == dist * dist
    quad = _quadrant(x, y)
    ans_str = f"{dist} m {quad}"
    other_quads = [q for q in ("North-East", "North-West", "South-East", "South-West") if q != quad]
    distractors = [f"{dist} m {other_quads[0]}", f"{dist} m {other_quads[1]}", f"{abs(x) + abs(y)} m {quad}"]
    path_txt = ", ".join(f"{amt} m {d}" for amt, d in steps)
    x_sq_txt = f"({x})²" if x < 0 else f"{x}²"
    y_sq_txt = f"({y})²" if y < 0 else f"{y}²"
    return _make_item(
        "log_hard_2d_pythagorean_quadrant", "Logical Reasoning", "Hard", "Direction & Distance",
        f"A courier travels {path_txt} from a depot. What is the straight-line distance and compass direction of the final position from the depot?",
        ans_str, distractors,
        f"Net displacement = ({x:+d} m East-West, {y:+d} m North-South). Distance = √({x_sq_txt} + {y_sq_txt}) = √{x * x + y * y} = {dist} m, direction = {quad}.",
        rng,
    )


def _log_hard_interleaved_series(rng: random.Random) -> dict[str, Any]:
    a0, da = rng.randint(3, 12), rng.randint(3, 7)
    b0, rb = rng.randint(2, 5), 2
    seq = []
    for i in range(4):
        seq.append(a0 + i * da)       # odd position (1,3,5,7)
        seq.append(b0 * (rb ** i))    # even position (2,4,6,8)
    shown = ", ".join(str(x) for x in seq[:-1])
    ans = seq[-1]
    opts, corr = _build_numeric_options(ans, rng, deltas=[-da, da, -b0, b0, -4, 4, -8, 8], min_value=1)
    return _make_item(
        "log_hard_interleaved_series", "Logical Reasoning", "Hard", "Interleaved Series",
        f"Identify the 8th term of the interleaved series: {shown}, ?",
        "", [],
        f"Odd terms increase by +{da} ({seq[0]}, {seq[2]}, {seq[4]}, {seq[6]}). Even terms double each time ({seq[1]}, {seq[3]}, {seq[5]}, {seq[7]}). So 8th term = {ans}.",
        rng, options_override=(opts, corr),
    )


def _log_hard_coded_precedence(rng: random.Random) -> dict[str, Any]:
    op_map = {"#": "+", "@": "-", "%": "*", "&": "/"}
    d = rng.randint(2, 6)
    q = rng.randint(2, 7)
    a = d * q
    b = rng.randint(2, 8)
    c = rng.randint(3, 9)
    e = rng.randint(2, 6)
    f = rng.randint(1, 5)
    # (a & d) # b % c @ e % f
    tokens = [a, "&", d, "#", b, "%", c, "@", e, "%", f]
    res = _eval_coded_expr(tokens, op_map)
    assert res.denominator == 1
    ans = res.numerator
    expr_str = f"{a} & {d} # {b} % {c} @ {e} % {f}"
    opts, corr = _build_numeric_options(ans, rng, deltas=[-b, b, -c, c, -e, e, -f, f, -7, 7])
    return _make_item(
        "log_hard_coded_precedence", "Logical Reasoning", "Hard", "Coded Operator Precedence",
        f"If # denotes +, @ denotes -, % denotes ×, and & denotes ÷, evaluate using standard operator precedence: {expr_str}",
        "", [],
        f"Translating yields {a} ÷ {d} + {b} × {c} - {e} × {f} = {q} + {b * c} - {e * f} = {ans}.",
        rng, options_override=(opts, corr),
    )


def _log_hard_nonuniform_cipher(rng: random.Random) -> dict[str, Any]:
    vowels = set("AEIOU")
    v_shift = rng.choice([2, 3])
    c_shift = rng.choice([-1, -2])

    def enc(word: str) -> str:
        chars = []
        for ch in word.upper():
            s = v_shift if ch in vowels else c_shift
            chars.append(chr((ord(ch) - 65 + s) % 26 + 65))
        return "".join(reversed(chars))

    w1, w2, target = rng.sample(_WORD_POOL_5, 3)
    ans = enc(target)
    no_rev = "".join(reversed(ans))
    flat_v = "".join(reversed(_shift_word(target, v_shift)))
    flat_c = "".join(reversed(_shift_word(target, c_shift)))
    candidates = [no_rev, flat_v, flat_c, _shift_word(ans, 1), _shift_word(ans, -1)]
    distractors = []
    seen = {ans}
    for cand in candidates:
        if cand not in seen:
            seen.add(cand)
            distractors.append(cand)
        if len(distractors) == 3:
            break
    return _make_item(
        "log_hard_nonuniform_cipher", "Logical Reasoning", "Hard", "Multi-Rule Cipher",
        f"In a cipher, every vowel (A, E, I, O, U) shifts +{v_shift}, every consonant shifts {c_shift}, and then the resulting string is reversed. Thus {w1} → {enc(w1)} and {w2} → {enc(w2)}. How is {target} encoded?",
        ans, distractors,
        f"Shifting vowels by +{v_shift} and consonants by {c_shift} in {target} gives {no_rev}; reversing yields {ans}.",
        rng,
    )


def _log_hard_leap_year_calendar(rng: random.Random) -> dict[str, Any]:
    y1 = rng.choice([2022, 2023, 2025, 2026])
    span = rng.choice([4, 5, 6, 7])
    y2 = y1 + span
    month, day = rng.choice([(1, 15), (2, 10), (3, 18), (5, 12), (7, 4), (9, 21), (11, 8)])
    d1 = datetime.date(y1, month, day)
    d2 = datetime.date(y2, month, day)
    leap_feb29_count = sum(
        1 for y in range(y1, y2 + 1)
        if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0))
        and d1 < datetime.date(y, 2, 29) <= d2
    )
    assert leap_feb29_count >= 1
    odd_days = (span + leap_feb29_count) % 7
    w1, w2 = d1.strftime("%A"), d2.strftime("%A")
    assert _WEEKDAYS[(_WEEKDAYS.index(w1) + odd_days) % 7] == w2
    distractors = rng.sample([d for d in _WEEKDAYS if d != w2], 3)
    leap_word = "day" if leap_feb29_count == 1 else "days"
    odd_word = "day" if odd_days == 1 else "days"
    return _make_item(
        "log_hard_leap_year_calendar", "Logical Reasoning", "Hard", "Leap-Year Calendar",
        f"If {d1.strftime('%B %d, %Y')} falls on a {w1}, what day of the week is {d2.strftime('%B %d, %Y')}?",
        w2, distractors,
        f"Span = {span} years plus {leap_feb29_count} leap {leap_word} = {span + leap_feb29_count} odd days ({odd_days} mod 7). Shifting {w1} forward by {odd_days} {odd_word} gives {w2}.",
        rng,
    )


# ---------------------------------------------------------------------------
# Template Registry
# ---------------------------------------------------------------------------

NUMERICAL_TEMPLATES: dict[str, dict[str, TemplateFn]] = {
    "Easy": {
        "num_easy_percentage_value": _num_easy_percentage_value,
        "num_easy_simple_interest_amount": _num_easy_simple_interest_amount,
        "num_easy_ratio_split": _num_easy_ratio_split,
        "num_easy_average_shift": _num_easy_average_shift,
        "num_easy_profit_loss_pct": _num_easy_profit_loss_pct,
        "num_easy_speed_distance_time": _num_easy_speed_distance_time,
        "num_easy_lcm_hcf_product": _num_easy_lcm_hcf_product,
        "num_easy_binary_to_decimal": _num_easy_binary_to_decimal,
        "num_easy_simple_work_rate": _num_easy_simple_work_rate,
        "num_easy_single_discount": _num_easy_single_discount,
        "num_easy_direct_proportion": _num_easy_direct_proportion,
        "num_easy_age_sum": _num_easy_age_sum,
    },
    "Medium": {
        "num_med_compound_interest": _num_med_compound_interest,
        "num_med_pipes_cisterns": _num_med_pipes_cisterns,
        "num_med_trains_relative_speed": _num_med_trains_relative_speed,
        "num_med_mixture_alligation": _num_med_mixture_alligation,
        "num_med_successive_discounts": _num_med_successive_discounts,
        "num_med_boats_streams": _num_med_boats_streams,
        "num_med_partnership_profit": _num_med_partnership_profit,
        "num_med_weighted_average": _num_med_weighted_average,
        "num_med_linear_word_problem": _num_med_linear_word_problem,
        "num_med_permutations_combinations": _num_med_permutations_combinations,
        "num_med_single_probability": _num_med_single_probability,
        "num_med_work_join_leave": _num_med_work_join_leave,
        "num_med_marked_price_profit": _num_med_marked_price_profit,
        "num_med_ap_gp_sum": _num_med_ap_gp_sum,
        "num_med_mensuration_pct_change": _num_med_mensuration_pct_change,
        "num_med_divisibility_remainder": _num_med_divisibility_remainder,
        "num_med_two_ratio_ages": _num_med_two_ratio_ages,
        "num_med_compound_proportion": _num_med_compound_proportion,
        "num_med_ci_si_diff_2yr": _num_med_ci_si_diff_2yr,
        "num_med_avg_speed_unequal_legs": _num_med_avg_speed_unequal_legs,
    },
    "Hard": {
        "num_hard_crt": _num_hard_crt,
        "num_hard_ci_si_diff_3yr": _num_hard_ci_si_diff_3yr,
        "num_hard_alternating_pipes": _num_hard_alternating_pipes,
        "num_hard_prob_without_replacement": _num_hard_prob_without_replacement,
        "num_hard_constrained_permutations": _num_hard_constrained_permutations,
        "num_hard_circular_track_meeting": _num_hard_circular_track_meeting,
        "num_hard_repeated_mixture": _num_hard_repeated_mixture,
        "num_hard_boat_quadratic": _num_hard_boat_quadratic,
    },
}

LOGICAL_TEMPLATES: dict[str, dict[str, TemplateFn]] = {
    "Easy": {
        "log_easy_series_basic": _log_easy_series_basic,
        "log_easy_uniform_shift_code": _log_easy_uniform_shift_code,
        "log_easy_single_turn_direction": _log_easy_single_turn_direction,
        "log_easy_linear_rank": _log_easy_linear_rank,
        "log_easy_odd_one_out_number": _log_easy_odd_one_out_number,
        "log_easy_clock_hour_shift": _log_easy_clock_hour_shift,
        "log_easy_simple_set_count": _log_easy_simple_set_count,
        "log_easy_letter_pos_sum": _log_easy_letter_pos_sum,
    },
    "Medium": {
        "log_med_second_diff_series": _log_med_second_diff_series,
        "log_med_2d_coord_direction": _log_med_2d_coord_direction,
        "log_med_pos_weighted_code": _log_med_pos_weighted_code,
        "log_med_calendar_shift": _log_med_calendar_shift,
        "log_med_clock_angle": _log_med_clock_angle,
        "log_med_2set_venn": _log_med_2set_venn,
        "log_med_coded_symbol_arith": _log_med_coded_symbol_arith,
        "log_med_ratio_age_rank": _log_med_ratio_age_rank,
        "log_med_missing_grid_num": _log_med_missing_grid_num,
        "log_med_step_shift_word_code": _log_med_step_shift_word_code,
        "log_med_queue_overlap": _log_med_queue_overlap,
        "log_med_speed_rank_order": _log_med_speed_rank_order,
    },
    "Hard": {
        "log_hard_3set_venn": _log_hard_3set_venn,
        "log_hard_2d_pythagorean_quadrant": _log_hard_2d_pythagorean_quadrant,
        "log_hard_interleaved_series": _log_hard_interleaved_series,
        "log_hard_coded_precedence": _log_hard_coded_precedence,
        "log_hard_nonuniform_cipher": _log_hard_nonuniform_cipher,
        "log_hard_leap_year_calendar": _log_hard_leap_year_calendar,
    },
}


# ---------------------------------------------------------------------------
# Strict Validation
# ---------------------------------------------------------------------------

def _norm_prompt(text: str) -> str:
    clean = re.sub(r"[^a-z0-9\s]", " ", str(text or "").lower())
    return re.sub(r"\s+", " ", clean).strip()


def validate_aptitude_item(item: dict[str, Any]) -> None:
    if item.get("section") not in APTITUDE_SECTIONS:
        raise ValueError(f"Invalid section: {item.get('section')!r}")
    if item.get("difficulty") not in APTITUDE_DIFFICULTY_ORDER:
        raise ValueError(f"Invalid difficulty: {item.get('difficulty')!r}")
    question = str(item.get("question") or "").strip()
    if len(question) < 10:
        raise ValueError(f"Question text too short: {item!r}")
    topic = str(item.get("topic") or "").strip()
    if not topic:
        raise ValueError(f"Missing topic on item: {item.get('id') or item.get('template_id')}")
    options = item.get("options")
    if not isinstance(options, dict) or set(options.keys()) != set(VALID_OPTIONS):
        raise ValueError(f"Options must have exact keys A, B, C, D: {options!r}")
    cleaned_opts = [str(options[k]).strip() for k in VALID_OPTIONS]
    if any(not v for v in cleaned_opts):
        raise ValueError(f"Empty option value found in item: {item.get('id') or item.get('template_id')}")
    if len({v.lower() for v in cleaned_opts}) != 4:
        raise ValueError(f"Options must be 4 distinct values: {options!r}")
    if item.get("correct") not in VALID_OPTIONS:
        raise ValueError(f"Invalid correct option key: {item.get('correct')!r}")
    explanation = str(item.get("explanation") or "").strip()
    if len(explanation) < 8:
        raise ValueError(f"Explanation too short on item: {item.get('id') or item.get('template_id')}")
    expl_lower = explanation.lower()
    for phrase in BANNED_EXPLANATION_PHRASES:
        if phrase in expl_lower:
            raise ValueError(
                f"Banned hedge phrase {phrase!r} found in explanation of {item.get('id') or item.get('template_id')}: {explanation!r}"
            )
    # Strict Syllogism Conclusion I/II consistency rule
    if any("conclusion i" in v.lower() or "conclusion ii" in v.lower() for v in cleaned_opts):
        q_low = question.lower()
        if "conclusion i:" not in q_low or "conclusion ii:" not in q_low:
            raise ValueError(
                f"Syllogism option references Conclusion I/II without explicit 'Conclusion I:' and 'Conclusion II:' in prompt: {question!r}"
            )


def validate_aptitude_assessment(questions: list[dict[str, Any]]) -> None:
    if len(questions) != APTITUDE_TOTAL_QUESTIONS:
        raise ValueError(f"Expected {APTITUDE_TOTAL_QUESTIONS} questions, got {len(questions)}.")
    ids = [q.get("id") for q in questions]
    if ids != list(range(1, APTITUDE_TOTAL_QUESTIONS + 1)):
        raise ValueError("Question IDs must be strictly sequential 1..60.")
    template_ids = [q.get("template_id") for q in questions]
    if any(not t for t in template_ids) or len(set(template_ids)) != APTITUDE_TOTAL_QUESTIONS:
        raise ValueError("Every question must have a unique non-empty template_id within an assessment.")

    section_counts = {sec: 0 for sec in APTITUDE_SECTIONS}
    sec_diff_counts = {
        sec: {diff: 0 for diff in APTITUDE_DIFFICULTY_ORDER}
        for sec in APTITUDE_SECTIONS
    }
    seen_prompts: set[str] = set()
    for q in questions:
        validate_aptitude_item(q)
        norm = _norm_prompt(q["question"])
        if norm in seen_prompts:
            raise ValueError(f"Duplicate question prompt detected at ID {q['id']}: {q['question']!r}")
        seen_prompts.add(norm)
        section_counts[q["section"]] += 1
        sec_diff_counts[q["section"]][q["difficulty"]] += 1

    for sec in APTITUDE_SECTIONS:
        if section_counts[sec] != APTITUDE_SECTION_COUNT:
            raise ValueError(f"Section {sec} has {section_counts[sec]} questions, expected {APTITUDE_SECTION_COUNT}.")
        for diff, expected in APTITUDE_DIFFICULTY_TARGET.items():
            if sec_diff_counts[sec][diff] != expected:
                raise ValueError(
                    f"Section {sec} difficulty {diff} has {sec_diff_counts[sec][diff]} questions, expected {expected}."
                )


# ---------------------------------------------------------------------------
# Blueprint Assembler
# ---------------------------------------------------------------------------

def _select_from_pool(
    pool_ids: list[str],
    needed: int,
    exclude_ids: set[str],
    rng: random.Random,
) -> list[str]:
    available = [pid for pid in pool_ids if pid not in exclude_ids]
    rng.shuffle(available)
    chosen = available[:needed]
    if len(chosen) < needed:
        fallback = [pid for pid in pool_ids if pid in exclude_ids and pid not in chosen]
        rng.shuffle(fallback)
        chosen.extend(fallback[: needed - len(chosen)])
    if len(chosen) != needed:
        raise ValueError(f"Pool size {len(pool_ids)} cannot satisfy required count {needed}.")
    return chosen


def _clone_bank_item(raw: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    corr_letter = raw["correct"]
    corr_text = raw["options"][corr_letter]
    question = raw["question"]
    # Keep labeled error-spotting choices (A)-(D) aligned with prompt labels.
    if all(f"({letter})" in question for letter in VALID_OPTIONS):
        options_override = ({k: raw["options"][k] for k in VALID_OPTIONS}, corr_letter)
        return _make_item(
            template_id=raw["id"],
            section=raw["section"],
            difficulty=raw["difficulty"],
            topic=raw["topic"],
            question=question,
            correct_text=corr_text,
            distractors=[],
            explanation=raw["explanation"],
            rng=rng,
            options_override=options_override,
        )
    distractors = [raw["options"][k] for k in VALID_OPTIONS if k != corr_letter]
    return _make_item(
        template_id=raw["id"],
        section=raw["section"],
        difficulty=raw["difficulty"],
        topic=raw["topic"],
        question=question,
        correct_text=corr_text,
        distractors=distractors,
        explanation=raw["explanation"],
        rng=rng,
    )


def generate_aptitude_assessment(
    exclude_template_ids: Optional[set[str]] = None,
    seed: Optional[int] = None,
    bank_path: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Generate a validated 60-question aptitude assessment deterministically."""
    rng = random.Random(seed)
    excluded = set(exclude_template_ids or ())
    bank_items = load_aptitude_bank(bank_path=bank_path)

    va_by_diff: dict[str, dict[str, dict[str, Any]]] = {d: {} for d in APTITUDE_DIFFICULTY_ORDER}
    lr_bank_by_diff: dict[str, dict[str, dict[str, Any]]] = {d: {} for d in APTITUDE_DIFFICULTY_ORDER}
    for item in bank_items:
        validate_aptitude_item(item)
        if item["section"] == "Verbal Ability":
            va_by_diff[item["difficulty"]][item["id"]] = item
        elif item["section"] == "Logical Reasoning":
            lr_bank_by_diff[item["difficulty"]][item["id"]] = item

    all_questions: list[dict[str, Any]] = []

    # Section 1: Numerical Ability (20 parameterized)
    num_section: list[dict[str, Any]] = []
    for diff in APTITUDE_DIFFICULTY_ORDER:
        needed = APTITUDE_DIFFICULTY_TARGET[diff]
        tmap = NUMERICAL_TEMPLATES[diff]
        picked_ids = _select_from_pool(list(tmap.keys()), needed, excluded, rng)
        for tid in picked_ids:
            num_section.append(tmap[tid](rng))
    rng.shuffle(num_section)
    all_questions.extend(num_section)

    # Section 2: Logical Reasoning (20 from combined parameterized + curated bank)
    lr_section: list[dict[str, Any]] = []
    for diff in APTITUDE_DIFFICULTY_ORDER:
        needed = APTITUDE_DIFFICULTY_TARGET[diff]
        factories: dict[str, Callable[[], dict[str, Any]]] = {}
        for tid, fn in LOGICAL_TEMPLATES[diff].items():
            factories[tid] = lambda f=fn: f(rng)
        for bid, bitem in lr_bank_by_diff[diff].items():
            factories[bid] = lambda raw=bitem: _clone_bank_item(raw, rng)
        picked_ids = _select_from_pool(list(factories.keys()), needed, excluded, rng)
        for tid in picked_ids:
            lr_section.append(factories[tid]())
    rng.shuffle(lr_section)
    all_questions.extend(lr_section)

    # Section 3: Verbal Ability (20 from curated bank)
    va_section: list[dict[str, Any]] = []
    for diff in APTITUDE_DIFFICULTY_ORDER:
        needed = APTITUDE_DIFFICULTY_TARGET[diff]
        bmap = va_by_diff[diff]
        picked_ids = _select_from_pool(list(bmap.keys()), needed, excluded, rng)
        for bid in picked_ids:
            va_section.append(_clone_bank_item(bmap[bid], rng))
    rng.shuffle(va_section)
    all_questions.extend(va_section)

    numbered: list[dict[str, Any]] = []
    for idx, q in enumerate(all_questions, start=1):
        entry = dict(q)
        entry["id"] = idx
        numbered.append(entry)

    validate_aptitude_assessment(numbered)
    return numbered
