"""Unit & stress tests for the deterministic Aptitude engine and curated bank."""

from __future__ import annotations

import datetime
import itertools
import math
import os
import random
import re
import sys
import unittest
from fractions import Fraction

_BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

import aptitude_engine as ae


class AptitudeBankTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bank = ae.load_aptitude_bank()

    def test_curated_bank_counts_and_schema(self) -> None:
        seen_ids: set[str] = set()
        seen_prompts: set[str] = set()
        counts: dict[tuple[str, str], int] = {}

        for item in self.bank:
            ae.validate_aptitude_item(item)
            bid = item["id"]
            self.assertNotIn(bid, seen_ids, f"Duplicate bank id: {bid}")
            seen_ids.add(bid)

            norm = ae._norm_prompt(item["question"])
            self.assertNotIn(norm, seen_prompts, f"Duplicate bank prompt: {bid}")
            seen_prompts.add(norm)

            key = (item["section"], item["difficulty"])
            counts[key] = counts.get(key, 0) + 1

        # Verbal Ability: exactly 60 (18 Easy, 30 Medium, 12 Hard)
        self.assertEqual(counts.get(("Verbal Ability", "Easy")), 18)
        self.assertEqual(counts.get(("Verbal Ability", "Medium")), 30)
        self.assertEqual(counts.get(("Verbal Ability", "Hard")), 12)
        self.assertEqual(sum(v for (s, _), v in counts.items() if s == "Verbal Ability"), 60)

        # Logical Reasoning bank: at least 32 (8 Easy, 16 Medium, 8 Hard)
        self.assertGreaterEqual(counts.get(("Logical Reasoning", "Easy"), 0), 8)
        self.assertGreaterEqual(counts.get(("Logical Reasoning", "Medium"), 0), 16)
        self.assertGreaterEqual(counts.get(("Logical Reasoning", "Hard"), 0), 8)
        self.assertGreaterEqual(sum(v for (s, _), v in counts.items() if s == "Logical Reasoning"), 32)

    def test_hard_verbal_items_are_substantial(self) -> None:
        hard_va = [q for q in self.bank if q["section"] == "Verbal Ability" and q["difficulty"] == "Hard"]
        self.assertEqual(len(hard_va), 12)
        for q in hard_va:
            self.assertGreaterEqual(len(q["question"]), 60, f"Hard Verbal item too short: {q['id']}")
            self.assertGreaterEqual(
                len(q["question"]) + max(len(v) for v in q["options"].values()),
                140,
                f"Hard Verbal prompt+options lack complexity: {q['id']}",
            )
            self.assertNotIn("synonym", q["topic"].lower())
            self.assertNotIn("antonym", q["topic"].lower())
            self.assertNotIn("preposition", q["topic"].lower())

    def test_syllogism_rule_holds_across_bank(self) -> None:
        for item in self.bank:
            opts_low = [v.lower() for v in item["options"].values()]
            if any("conclusion i" in v or "conclusion ii" in v for v in opts_low):
                q_low = item["question"].lower()
                self.assertIn("conclusion i:", q_low, item["id"])
                self.assertIn("conclusion ii:", q_low, item["id"])

    def test_verbal_explanations_avoid_hardcoded_option_letters(self) -> None:
        bad_letter_ref = re.compile(
            r"\b(?:option|part|choice|supports?|supporting)\s+[A-D]\b|"
            r"(?:^|[.;\s])([A-D])\s+(?:attaches|compares|dangles?|requires?|breaks?|places?|gives?|is\s+correct|correctly|uses?|contains?|mixes?)",
            re.I,
        )
        for item in self.bank:
            if item["section"] == "Verbal Ability" and item["topic"] not in ("Para-jumbles", "Error Spotting"):
                self.assertIsNone(
                    bad_letter_ref.search(item["explanation"]),
                    f"Hardcoded option letter in {item['id']}: {item['explanation']}",
                )
            if item["topic"] == "Error Spotting":
                cloned = ae._clone_bank_item(item, random.Random(7))
                self.assertEqual(cloned["options"], item["options"])
                self.assertEqual(cloned["correct"], item["correct"])

    def test_seating_and_order_puzzles_have_unique_solutions(self) -> None:
        # lr_med_05: A=1, C=2, E=5, D=B+1 -> middle (3) == B
        sols = [
            p for p in itertools.permutations("ABCDE")
            if p[0] == "A" and p.index("D") == p.index("B") + 1 and p.index("C") == p.index("A") + 1 and p[4] == "E"
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][2], "B")

        # lr_med_06: R=3, P=4, S=Q+1 -> extreme right (5) == T
        sols = [
            p for p in itertools.permutations("PQRST")
            if p[2] == "R" and p.index("P") == p.index("R") + 1 and p.index("S") == p.index("Q") + 1
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][4], "T")

        # lr_med_07: M=3, K=2, N=1, |O-M|!=1 -> extreme right (5) == O
        sols = [
            p for p in itertools.permutations("KLMNO")
            if p[2] == "M" and p.index("K") == p.index("M") - 1 and p[0] == "N" and abs(p.index("O") - p.index("M")) != 1
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][4], "O")

        # lr_med_08: 4-seat circle facing center (right = +1, left = -1)
        sols = [
            p for p in itertools.permutations("ABCD")
            if p[0] == "A" and p[2] == "C" and p[1] == "B"
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][(sols[0].index("C") - 1) % 4], "B")

        # lr_hard_01: 6-seat circle facing center (fix A=0 up to rotation)
        sols = [
            p for p in itertools.permutations("ABCDEF")
            if p[0] == "A"
            and p[3] == "D"
            and p[(p.index("A") + 1) % 6] == "E"
            and p[(p.index("D") - 1) % 6] == "B"
            and abs(p.index("F") - 0) not in (1, 5)
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][(sols[0].index("F") + 3) % 6], "E")

        # lr_hard_02: 6-seat circle facing center (fix P=0 up to rotation)
        sols = [
            p for p in itertools.permutations("PQRSTU")
            if p[0] == "P"
            and p[3] == "S"
            and p[(p.index("P") + 2) % 6] == "Q"
            and p[(p.index("S") + 1) % 6] == "T"
            and (p.index("U") - p.index("Q")) % 6 not in (1, 5)
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][(sols[0].index("R") + 3) % 6], "T")

        # lr_hard_03: 7-seat row facing north
        sols = [
            p for p in itertools.permutations("ABCDEFG")
            if p[3] == "D"
            and p.index("B") == p.index("D") - 2
            and p.index("G") in (0, 6)
            and p.index("G") == p.index("F") + 1
            and p.index("E") == p.index("B") + 1
            and p[0] != "C"
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][4], "C")

        # lr_hard_08: Mon-Sat (0..5)
        sols = [
            p for p in itertools.permutations("UVWXYZ")
            if p[2] == "W"
            and p.index("U") < p.index("W")
            and p[0] != "U"
            and p.index("X") == p.index("V") + 1
            and p.index("Z") > p.index("X")
        ]
        self.assertEqual(len(sols), 1)
        self.assertEqual(sols[0][0], "Y")


class AptitudeTemplateTests(unittest.TestCase):
    def test_template_family_counts(self) -> None:
        self.assertEqual(len(ae.NUMERICAL_TEMPLATES["Easy"]), 12)
        self.assertEqual(len(ae.NUMERICAL_TEMPLATES["Medium"]), 20)
        self.assertEqual(len(ae.NUMERICAL_TEMPLATES["Hard"]), 8)
        self.assertEqual(len(ae.LOGICAL_TEMPLATES["Easy"]), 8)
        self.assertEqual(len(ae.LOGICAL_TEMPLATES["Medium"]), 12)
        self.assertEqual(len(ae.LOGICAL_TEMPLATES["Hard"]), 6)

    def _independent_verify(self, item: dict) -> None:
        tid = item["template_id"]
        q = item["question"]
        ans = item["options"][item["correct"]]

        if tid == "num_easy_binary_to_decimal":
            bits = re.search(r"([01]+)₂", q).group(1)
            self.assertEqual(int(ans), int(bits, 2))
        elif tid == "num_easy_lcm_hcf_product":
            lcm_v, hcf_v = map(int, re.findall(r"\d+", q))
            self.assertEqual(int(ans), lcm_v * hcf_v)
        elif tid == "num_med_compound_interest":
            p_str, yrs_str, r_str = re.search(r"Rs\. ([\d,]+).*?(\d+) years at (\d+)%", q).groups()
            p, yrs, r = int(p_str.replace(",", "")), int(yrs_str), int(r_str)
            exact = p * (Fraction(100 + r, 100) ** yrs)
            self.assertEqual(exact.denominator, 1)
            self.assertEqual(ans, f"Rs. {exact.numerator:,}")
        elif tid == "num_hard_crt":
            r1, r2, r3, m1, m2, m3 = map(int, re.findall(r"\d+", q))
            n = int(ans)
            self.assertEqual(n % m1, r1)
            self.assertEqual(n % m2, r2)
            self.assertEqual(n % m3, r3)
            smaller = [x for x in range(1, n) if x % m1 == r1 and x % m2 == r2 and x % m3 == r3]
            self.assertEqual(smaller, [])
        elif tid == "num_hard_ci_si_diff_3yr":
            p_str, r_str = re.search(r"Rs\. ([\d,]+).*?at (\d+)%", q).groups()
            p, r = int(p_str.replace(",", "")), int(r_str)
            diff = p * (Fraction(100 + r, 100) ** 3 - 1) - p * Fraction(3 * r, 100)
            self.assertEqual(diff.denominator, 1)
            self.assertEqual(ans, f"Rs. {diff.numerator:,}")
        elif tid == "num_hard_circular_track_meeting":
            length, s1, s2, s3 = map(int, re.findall(r"\d+", q))
            ans_s = int(re.search(r"\d+", ans).group(0))
            self.assertEqual(ans_s, math.lcm(length // s1, length // s2, length // s3))
        elif tid == "num_hard_repeated_mixture":
            vol, drawn, _, ops = map(int, re.findall(r"\d+", q))
            exact = vol * (Fraction(vol - drawn, vol) ** ops)
            expected = f"{ae._fmt_num(exact)} L"
            self.assertEqual(ans, expected)
        elif tid == "num_hard_boat_quadratic":
            d, _, T, v = map(int, re.findall(r"\d+", q))
            u = int(re.search(r"\d+", ans).group(0))
            self.assertGreater(u, v)
            self.assertEqual(Fraction(d, u - v) + Fraction(d, u + v), Fraction(T, 1))
        elif tid == "num_med_partnership_profit":
            caps = re.findall(r"Rs\. ([\d,]+)", q)
            self.assertGreaterEqual(len(caps), 2)
            self.assertNotEqual(int(caps[0].replace(",", "")), int(caps[1].replace(",", "")))
        elif tid == "num_med_single_probability":
            self.assertNotRegex(item["explanation"], r"(\d+/\d+) = \1\b")
            if "two fair six-sided dice" in q.lower():
                target = int(re.search(r"is (\d+)\?", q).group(1))
                fav = sum(1 for i in range(1, 7) for j in range(1, 7) if i + j == target)
                expected = Fraction(fav, 36)
            else:
                r, b, g = map(int, re.findall(r"(\d+) (?:red|blue|green)", q))
                expected = Fraction(
                    math.comb(r, 2) + math.comb(b, 2) + math.comb(g, 2),
                    math.comb(r + b + g, 2),
                )
            self.assertEqual(ans, f"{expected.numerator}/{expected.denominator}")
        elif tid == "num_med_avg_speed_unequal_legs":
            self.assertNotRegex(item["explanation"], r"/ \(\d+\)")
        elif tid == "num_hard_alternating_pipes":
            a, b = map(int, re.findall(r"\d+", q)[:2])
            filled = Fraction(0, 1)
            hrs = 0
            while filled < 1:
                rate = Fraction(1, a) if hrs % 2 == 0 else Fraction(1, b)
                if filled + rate >= 1:
                    total_mins = (Fraction(hrs, 1) + (1 - filled) / rate) * 60
                    break
                filled += rate
                hrs += 1
            hh, mm = divmod(int(total_mins), 60)
            expected = f"{hh} h {mm} min" if mm else f"{hh} hours"
            self.assertEqual(ans, expected)
            self.assertIn("full cycle", item["explanation"])
            self.assertIn("leaving", item["explanation"])
        elif tid == "log_med_clock_angle":
            h, m = map(int, re.search(r"(\d+):(\d+)", q).groups())
            ang = abs(Fraction(30 * h, 1) - Fraction(11 * m, 2))
            ang = min(ang, Fraction(360, 1) - ang)
            self.assertEqual(ans, f"{int(ang)}°")
            self.assertIn("smaller angle between the hands", item["explanation"])
            self.assertNotIn("reflex/acute", item["explanation"])
        elif tid == "log_med_ratio_age_rank":
            m = re.search(
                r"([A-Za-z]+), ([A-Za-z]+), and ([A-Za-z]+) share (\d+) points in a quiz such that "
                r"[A-Za-z]+:[A-Za-z]+ = (\d+):(\d+) and [A-Za-z]+:[A-Za-z]+ = (\d+):(\d+)\.",
                q,
            )
            a, b, c = m.group(1), m.group(2), m.group(3)
            total, p, q_r, r, s = map(int, m.groups()[3:])
            lcm_b = math.lcm(q_r, r)
            ra, rb, rc = p * (lcm_b // q_r), lcm_b, s * (lcm_b // r)
            g = math.gcd(ra, rb, rc)
            ra, rb, rc = ra // g, rb // g, rc // g
            self.assertEqual(total % (ra + rb + rc), 0)
            k = total // (ra + rb + rc)
            shares = {a: ra * k, b: rb * k, c: rc * k}
            diff_m = re.search(r"more points did ([A-Za-z]+) earn than ([A-Za-z]+)\?", q)
            if diff_m:
                self.assertEqual(int(ans), shares[diff_m.group(1)] - shares[diff_m.group(2)])
            else:
                one_m = re.search(r"How many points did ([A-Za-z]+) earn\?", q)
                self.assertEqual(int(ans), shares[one_m.group(1)])
        elif tid == "log_med_missing_grid_num":
            m = re.search(
                r"Row 1: (\d+), (\d+), (\d+) \| Row 2: (\d+), (\d+), (\d+) \| Row 3: (\d+), (\d+), \?",
                q,
            )
            x1, y1, z1, x2, y2, z2, x3, y3 = map(int, m.groups())
            det = x1 * y2 - y1 * x2
            self.assertNotEqual(det, 0)
            a_sol = Fraction(z1 * y2 - y1 * z2, det)
            b_sol = Fraction(x1 * z2 - z1 * x2, det)
            self.assertEqual(a_sol.denominator, 1)
            self.assertEqual(b_sol.denominator, 1)
            self.assertEqual(int(ans), a_sol.numerator * x3 + b_sol.numerator * y3)
        elif tid == "log_med_step_shift_word_code":
            self.assertNotIn("+1", q)
            m = re.search(
                r"language, ([A-Z]+) is written as ([A-Z]+) and ([A-Z]+) is written as ([A-Z]+).*?how is ([A-Z]+) written\?",
                q,
            )
            w1, c1, w2, c2, target = m.groups()
            self.assertEqual(len({w1, w2, target}), 3)
            enc = lambda w: "".join(chr((ord(ch) - 65 + (i + 1)) % 26 + 65) for i, ch in enumerate(w))
            self.assertEqual(c1, enc(w1))
            self.assertEqual(c2, enc(w2))
            self.assertEqual(ans, enc(target))
        elif tid == "log_med_speed_rank_order":
            entries = re.findall(r"([A-Za-z]+) \((\d+) m in (\d+) s\)", q)
            self.assertEqual(len(entries), 5)
            parsed = [(n, int(d), int(t), Fraction(int(d), int(t))) for n, d, t in entries]
            self.assertEqual(len({d for _, d, _, _ in parsed}), 5)
            self.assertEqual(len({sp for _, _, _, sp in parsed}), 5)
            ordered = sorted(parsed, key=lambda x: x[3], reverse=True)
            label_to_idx = {"fastest": 0, "2nd fastest": 1, "3rd fastest": 2, "slowest": 4}
            rank_m = re.search(r"who was the (fastest|2nd fastest|3rd fastest|slowest)\?", q)
            self.assertEqual(ans, ordered[label_to_idx[rank_m.group(1)]][0])
        elif tid == "log_med_2d_coord_direction":
            m = re.search(r"walks (\d+) m (\w+), turns 90° (\w+) and walks (\d+) m, then turns 90° (\w+) and walks (\d+) m", q)
            d1, dir1, t1, d2, t2, d3 = int(m.group(1)), m.group(2), m.group(3), int(m.group(4)), m.group(5), int(m.group(6))
            dir2 = ae._turn_dir(dir1, t1)
            dir3 = ae._turn_dir(dir2, t2)
            x, y = 0, 0
            for d, dist in ((dir1, d1), (dir2, d2), (dir3, d3)):
                vx, vy = ae._DIR_VECTORS[d]
                x += vx * dist
                y += vy * dist
            self.assertEqual(ans, ae._quadrant(x, y))
        elif tid == "log_hard_2d_pythagorean_quadrant":
            moves = re.findall(r"(\d+) m (North|South|East|West)", q)
            x, y = 0, 0
            for dist_s, d in moves:
                vx, vy = ae._DIR_VECTORS[d]
                x += vx * int(dist_s)
                y += vy * int(dist_s)
            dist = math.isqrt(x * x + y * y)
            self.assertEqual(dist * dist, x * x + y * y)
            self.assertEqual(ans, f"{dist} m {ae._quadrant(x, y)}")
            self.assertNotRegex(item["explanation"], r"-\d+²")
        elif tid == "log_med_calendar_shift":
            m_dates = re.findall(r"(January|February|March|April|May|June|July|August|September|October|November|December) (\d+)", q)
            d1 = datetime.datetime.strptime(f"{m_dates[0][0]} {m_dates[0][1]} 2023", "%B %d %Y").date()
            d2 = datetime.datetime.strptime(f"{m_dates[1][0]} {m_dates[1][1]} 2023", "%B %d %Y").date()
            self.assertEqual(ans, d2.strftime("%A"))
        elif tid == "log_hard_leap_year_calendar":
            dates = re.findall(r"(January|February|March|April|May|June|July|August|September|October|November|December) \d+, \d{4}", q)
            full_dates = re.findall(r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d+, \d{4}", q)
            self.assertEqual(len(dates), 2)
            d2 = datetime.datetime.strptime(full_dates[1], "%B %d, %Y").date()
            self.assertEqual(ans, d2.strftime("%A"))
            self.assertNotIn("day(s)", item["explanation"])
            self.assertNotIn("1 leap days", item["explanation"])
            self.assertNotRegex(item["explanation"], r"\bby 1 days\b")
        elif tid == "log_hard_3set_venn":
            nums = list(map(int, re.findall(r"\d+", q)))
            total, nA, nB, nC, nAB, nBC, nAC, abc = nums
            union = nA + nB + nC - nAB - nBC - nAC + abc
            if "NONE" in q:
                self.assertEqual(int(ans), total - union)
            else:
                only_a = nA - nAB - nAC + abc
                only_b = nB - nAB - nBC + abc
                only_c = nC - nAC - nBC + abc
                self.assertEqual(int(ans), only_a + only_b + only_c)
        elif tid == "log_hard_coded_precedence":
            expr = q.split(": ", 1)[1].strip()
            py_expr = expr.replace("#", "+").replace("@", "-").replace("%", "*").replace("&", "//")
            self.assertEqual(int(ans), eval(py_expr, {"__builtins__": {}}, {}))

    def test_all_templates_pass_10_random_seeds(self) -> None:
        all_registries = (ae.NUMERICAL_TEMPLATES, ae.LOGICAL_TEMPLATES)
        for registry in all_registries:
            for diff, tmap in registry.items():
                for tid, fn in tmap.items():
                    for seed in range(10):
                        rng = random.Random(1000 + seed * 31)
                        item = fn(rng)
                        self.assertEqual(item["template_id"], tid)
                        self.assertEqual(item["difficulty"], diff)
                        ae.validate_aptitude_item(item)
                        self._independent_verify(item)


class AptitudeAssemblerTests(unittest.TestCase):
    def test_20_consecutive_assessments_zero_repeats(self) -> None:
        prev_ids: set[str] = set()
        for idx in range(20):
            qs = ae.generate_aptitude_assessment(
                exclude_template_ids=prev_ids or None,
                seed=5000 + idx,
            )
            ae.validate_aptitude_assessment(qs)
            curr_ids = {q["template_id"] for q in qs}
            if prev_ids:
                overlap = prev_ids & curr_ids
                self.assertEqual(overlap, set(), f"Consecutive repeat at step {idx}: {overlap}")
            prev_ids = curr_ids

    def test_deterministic_seed_reproducibility(self) -> None:
        a = ae.generate_aptitude_assessment(seed=42)
        b = ae.generate_aptitude_assessment(seed=42)
        c = ae.generate_aptitude_assessment(seed=99)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_validator_rejects_bad_items(self) -> None:
        valid = {
            "id": "t1",
            "section": "Logical Reasoning",
            "difficulty": "Easy",
            "topic": "Syllogisms",
            "question": "Statements: All A are B.\nConclusion I: Some B are A.\nConclusion II: No B is A.",
            "options": {
                "A": "Only Conclusion I follows",
                "B": "Only Conclusion II follows",
                "C": "Both follow",
                "D": "Neither follows",
            },
            "correct": "A",
            "explanation": "All A being B guarantees some B are A.",
        }
        ae.validate_aptitude_item(valid)

        # Missing Conclusion I/II in prompt
        bad_syl = dict(valid, question="Statements: All A are B. Conclusion: Some B are A.")
        with self.assertRaises(ValueError):
            ae.validate_aptitude_item(bad_syl)

        # Hedge phrases
        for phrase in ("oops", "wait correction", "closest", "not in options"):
            bad_hedge = dict(valid, explanation=f"Result looks valid, {phrase} option A.")
            with self.assertRaises(ValueError):
                ae.validate_aptitude_item(bad_hedge)

        # Duplicate options
        bad_opts = dict(valid, options={"A": "10", "B": "10", "C": "20", "D": "30"})
        with self.assertRaises(ValueError):
            ae.validate_aptitude_item(bad_opts)


if __name__ == "__main__":
    unittest.main()
