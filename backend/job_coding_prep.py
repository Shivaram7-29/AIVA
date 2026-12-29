"""Job-Specific Coding Preparation router and curated question selector.

Extends AIVA without modifying or disturbing the existing Coding Round
question bank, routes, or attempt storage. Reuses Judge0Provider and
evaluation helpers from coding_router.py for code execution.
"""

from __future__ import annotations

import asyncio
import copy
import datetime
import hashlib
import json
import os
import re
import threading
import time
from typing import Any, Callable, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

import coding_bank
import coding_router

router = APIRouter(prefix="/job-coding-prep", tags=["job-coding-prep"])

_PROGRESS_DIR = os.path.join(os.path.dirname(__file__), "data", "job_coding_progress")
os.makedirs(_PROGRESS_DIR, exist_ok=True)
_progress_lock = threading.Lock()

# Dependency-injected auth resolver from main.py (falls back to Bearer verification if needed)
_auth_resolver: Optional[Callable[[Request], str]] = None


def configure_auth_resolver(resolver: Callable[[Request], str]) -> None:
    global _auth_resolver
    _auth_resolver = resolver


def _require_user_id(request: Request) -> str:
    if _auth_resolver is None:
        raise HTTPException(status_code=500, detail="Authentication resolver is not configured.")
    return _auth_resolver(request)


# Verified LeetCode URLs + role/skill metadata for the 9 existing runnable problems
_EXISTING_PROBLEM_META: dict[str, dict[str, Any]] = {
    "pair-sum-target": {
        "leetcode_url": "https://leetcode.com/problems/two-sum/",
        "roles": ["sde", "backend", "frontend", "fullstack", "ai_ml", "data"],
        "keywords": ["python", "java", "javascript", "c++", "arrays", "hashing", "api", "sql", "backend"],
    },
    "balanced-brackets-validator": {
        "leetcode_url": "https://leetcode.com/problems/valid-parentheses/",
        "roles": ["sde", "backend", "frontend", "fullstack"],
        "keywords": ["javascript", "typescript", "parser", "dom", "html", "stacks", "strings", "validation"],
    },
    "first-unique-character": {
        "leetcode_url": "https://leetcode.com/problems/first-unique-character-in-a-string/",
        "roles": ["sde", "backend", "frontend", "fullstack", "ai_ml", "data"],
        "keywords": ["python", "javascript", "strings", "nlp", "text", "hashing", "data"],
    },
    "subarray-sum-equals-k": {
        "leetcode_url": "https://leetcode.com/problems/subarray-sum-equals-k/",
        "roles": ["sde", "backend", "ai_ml", "data"],
        "keywords": ["python", "java", "prefix sum", "hashing", "analytics", "metrics", "sql"],
    },
    "container-most-water": {
        "leetcode_url": "https://leetcode.com/problems/container-with-most-water/",
        "roles": ["sde", "frontend", "fullstack", "backend"],
        "keywords": ["two pointers", "arrays", "optimization", "javascript", "c++", "java"],
    },
    "binary-tree-level-max-sum": {
        "leetcode_url": "https://leetcode.com/problems/maximum-level-sum-of-a-binary-tree/",
        "roles": ["sde", "backend", "frontend", "ai_ml"],
        "keywords": ["trees", "bfs", "dom", "hierarchy", "graph", "python", "java"],
    },
    "edit-distance-strings": {
        "leetcode_url": "https://leetcode.com/problems/edit-distance/",
        "roles": ["ai_ml", "sde", "data"],
        "keywords": ["nlp", "llm", "machine learning", "ai", "strings", "dynamic programming", "python"],
    },
    "longest-increasing-subsequence": {
        "leetcode_url": "https://leetcode.com/problems/longest-increasing-subsequence/",
        "roles": ["sde", "ai_ml", "data"],
        "keywords": ["dynamic programming", "binary search", "sequence", "python", "c++", "algorithms"],
    },
    "largest-rectangle-histogram": {
        "leetcode_url": "https://leetcode.com/problems/largest-rectangle-in-histogram/",
        "roles": ["sde", "backend", "fullstack"],
        "keywords": ["stack", "monotonic", "arrays", "optimization", "c++", "java"],
    },
}


def _make_starter_code(py_sig: str, java_body: str, cpp_body: str, js_body: str) -> dict[str, str]:
    return {
        "python": py_sig,
        "java": java_body,
        "cpp": cpp_body,
        "javascript": js_body,
    }


# Additional curated, runnable problems with verified LeetCode URLs
_EXTRA_PROBLEMS: list[dict[str, Any]] = [
    {
        "id": "best-time-buy-sell-stock",
        "title": "Best Time to Buy and Sell Stock",
        "difficulty": "Easy",
        "topic": "Arrays & Greedy",
        "leetcode_url": "https://leetcode.com/problems/best-time-to-buy-and-sell-stock/",
        "roles": ["sde", "data", "ai_ml", "backend", "frontend", "fullstack"],
        "keywords": ["python", "sql", "pandas", "finance", "analytics", "arrays", "greedy", "time series"],
        "points": 10,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": (
            "Given an integer n followed by n daily stock prices, compute the maximum profit you can "
            "achieve from a single buy and a single sell on a later day. If no profit is possible, print 0."
        ),
        "constraints": ["1 <= n <= 10^5", "0 <= price[i] <= 10^4"],
        "input_format": "First line: integer n. Second line: n space-separated integers.",
        "output_format": "Single integer representing maximum profit.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    data = sys.stdin.read().split()\n    if not data:\n        return\n    n = int(data[0])\n    prices = list(map(int, data[1:1+n]))\n    # Write your solution here\n    print(0)\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt();\n        int[] prices = new int[n];\n        for (int i = 0; i < n; i++) prices[i] = sc.nextInt();\n        System.out.println(0);\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n    int n; if (!(cin >> n)) return 0;\n    vector<int> prices(n);\n    for (int i = 0; i < n; i++) cin >> prices[i];\n    cout << 0 << \"\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst data = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\nif (data.length) {\n  const n = data[0];\n  const prices = data.slice(1, 1 + n);\n  console.log(0);\n}\n",
        ),
        "sample_test_cases": [
            {"input": "6\n7 1 5 3 6 4\n", "expected_output": "5", "explanation": "Buy at 1 and sell at 6 for profit 5."},
            {"input": "5\n7 6 4 3 1\n", "expected_output": "0", "explanation": "Prices only decrease, so max profit is 0."},
        ],
        "hidden_test_cases": [
            {"input": "1\n5\n", "expected_output": "0"},
            {"input": "4\n1 2 3 4\n", "expected_output": "3"},
        ],
    },
    {
        "id": "valid-anagram",
        "title": "Valid Anagram",
        "difficulty": "Easy",
        "topic": "Strings & Hashing",
        "leetcode_url": "https://leetcode.com/problems/valid-anagram/",
        "roles": ["sde", "frontend", "backend", "fullstack", "ai_ml"],
        "keywords": ["strings", "hashing", "javascript", "python", "nlp", "text"],
        "points": 10,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given two lowercase strings s and t on separate lines, print true if t is an anagram of s, and false otherwise.",
        "constraints": ["1 <= |s|, |t| <= 5 * 10^4", "Strings contain lowercase English letters"],
        "input_format": "Line 1: string s. Line 2: string t.",
        "output_format": "true or false",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    lines = sys.stdin.read().splitlines()\n    if len(lines) < 2:\n        return\n    s, t = lines[0].strip(), lines[1].strip()\n    # Write your solution here\n    print('false')\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextLine()) return;\n        String s = sc.nextLine().trim();\n        String t = sc.hasNextLine() ? sc.nextLine().trim() : \"\";\n        System.out.println(\"false\");\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    string s, t;\n    if (!getline(cin, s) || !getline(cin, t)) return 0;\n    cout << \"false\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst lines = fs.readFileSync(0, 'utf8').trim().split(/\\r?\\n/);\nif (lines.length >= 2) {\n  const [s, t] = lines;\n  console.log('false');\n}\n",
        ),
        "sample_test_cases": [
            {"input": "anagram\nnagaram\n", "expected_output": "true", "explanation": "Both strings contain the exact same character counts."},
            {"input": "rat\ncar\n", "expected_output": "false", "explanation": "Characters differ."},
        ],
        "hidden_test_cases": [
            {"input": "a\na\n", "expected_output": "true"},
            {"input": "ab\na\n", "expected_output": "false"},
        ],
    },
    {
        "id": "binary-search-target",
        "title": "Binary Search",
        "difficulty": "Easy",
        "topic": "Binary Search",
        "leetcode_url": "https://leetcode.com/problems/binary-search/",
        "roles": ["sde", "backend", "frontend", "fullstack", "data"],
        "keywords": ["binary search", "arrays", "algorithms", "c++", "java", "python"],
        "points": 10,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given a sorted array of n distinct integers and a target value, print the 0-based index of target, or -1 if not found.",
        "constraints": ["1 <= n <= 10^4", "Array is sorted in ascending order"],
        "input_format": "Line 1: n target. Line 2: n sorted integers.",
        "output_format": "Single integer index or -1.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    data = sys.stdin.read().split()\n    if not data:\n        return\n    n, target = int(data[0]), int(data[1])\n    nums = list(map(int, data[2:2+n]))\n    # Implement binary search\n    print(-1)\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt(), target = sc.nextInt();\n        int[] nums = new int[n];\n        for (int i = 0; i < n; i++) nums[i] = sc.nextInt();\n        System.out.println(-1);\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    int n, target; if (!(cin >> n >> target)) return 0;\n    vector<int> nums(n);\n    for (int i = 0; i < n; i++) cin >> nums[i];\n    cout << -1 << \"\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst d = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\nif (d.length >= 2) {\n  const [n, target] = d;\n  const nums = d.slice(2, 2 + n);\n  console.log(-1);\n}\n",
        ),
        "sample_test_cases": [
            {"input": "6 9\n-1 0 3 5 9 12\n", "expected_output": "4", "explanation": "9 exists at index 4."},
            {"input": "6 2\n-1 0 3 5 9 12\n", "expected_output": "-1", "explanation": "2 is not in the array."},
        ],
        "hidden_test_cases": [
            {"input": "1 5\n5\n", "expected_output": "0"},
            {"input": "3 1\n2 4 6\n", "expected_output": "-1"},
        ],
    },
    {
        "id": "climbing-stairs-ways",
        "title": "Climbing Stairs",
        "difficulty": "Easy",
        "topic": "Dynamic Programming",
        "leetcode_url": "https://leetcode.com/problems/climbing-stairs/",
        "roles": ["sde", "ai_ml", "data", "backend", "frontend"],
        "keywords": ["dynamic programming", "recursion", "python", "algorithms"],
        "points": 10,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "You are climbing a staircase of n steps. Each time you can climb 1 or 2 steps. Print the number of distinct ways to reach the top.",
        "constraints": ["1 <= n <= 45"],
        "input_format": "Single integer n.",
        "output_format": "Single integer count of distinct ways.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    s = sys.stdin.read().strip()\n    if not s:\n        return\n    n = int(s)\n    # Write your DP solution\n    print(1)\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt();\n        System.out.println(1);\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    int n; if (!(cin >> n)) return 0;\n    cout << 1 << \"\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst n = parseInt(fs.readFileSync(0, 'utf8').trim(), 10);\nif (!Number.isNaN(n)) console.log(1);\n",
        ),
        "sample_test_cases": [
            {"input": "2\n", "expected_output": "2", "explanation": "1+1 or 2."},
            {"input": "3\n", "expected_output": "3", "explanation": "1+1+1, 1+2, or 2+1."},
        ],
        "hidden_test_cases": [
            {"input": "1\n", "expected_output": "1"},
            {"input": "5\n", "expected_output": "8"},
        ],
    },
    {
        "id": "maximum-subarray-sum",
        "title": "Maximum Subarray",
        "difficulty": "Medium",
        "topic": "Arrays & Kadane",
        "leetcode_url": "https://leetcode.com/problems/maximum-subarray/",
        "roles": ["sde", "ai_ml", "data", "backend", "fullstack"],
        "keywords": ["arrays", "kadane", "dynamic programming", "python", "data", "statistics"],
        "points": 20,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given an integer n followed by n integers, find the contiguous subarray with the largest sum and print its sum.",
        "constraints": ["1 <= n <= 10^5", "-10^4 <= nums[i] <= 10^4"],
        "input_format": "Line 1: integer n. Line 2: n integers.",
        "output_format": "Single integer maximum subarray sum.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    d = sys.stdin.read().split()\n    if not d:\n        return\n    n = int(d[0])\n    nums = list(map(int, d[1:1+n]))\n    print(nums[0])\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt();\n        int[] nums = new int[n];\n        for (int i = 0; i < n; i++) nums[i] = sc.nextInt();\n        System.out.println(nums[0]);\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    int n; if (!(cin >> n)) return 0;\n    vector<int> nums(n);\n    for (int i = 0; i < n; i++) cin >> nums[i];\n    cout << nums[0] << \"\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst d = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\nif (d.length) {\n  const n = d[0];\n  const nums = d.slice(1, 1 + n);\n  console.log(nums[0]);\n}\n",
        ),
        "sample_test_cases": [
            {"input": "9\n-2 1 -3 4 -1 2 1 -5 4\n", "expected_output": "6", "explanation": "Subarray [4,-1,2,1] has the largest sum 6."},
            {"input": "1\n1\n", "expected_output": "1", "explanation": "Single element subarray."},
        ],
        "hidden_test_cases": [
            {"input": "5\n5 4 -1 7 8\n", "expected_output": "23"},
            {"input": "3\n-3 -2 -1\n", "expected_output": "-1"},
        ],
    },
    {
        "id": "product-except-self",
        "title": "Product of Array Except Self",
        "difficulty": "Medium",
        "topic": "Arrays & Prefix",
        "leetcode_url": "https://leetcode.com/problems/product-of-array-except-self/",
        "roles": ["sde", "backend", "ai_ml", "data", "fullstack"],
        "keywords": ["arrays", "prefix", "python", "numpy", "backend", "algorithms"],
        "points": 20,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given n integers, print n space-separated integers where output[i] equals the product of all elements except nums[i], without using division.",
        "constraints": ["2 <= n <= 10^5"],
        "input_format": "Line 1: integer n. Line 2: n integers.",
        "output_format": "n space-separated integers.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    d = sys.stdin.read().split()\n    if not d:\n        return\n    n = int(d[0])\n    nums = list(map(int, d[1:1+n]))\n    print(' '.join(['0'] * n))\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt();\n        int[] nums = new int[n];\n        for (int i = 0; i < n; i++) nums[i] = sc.nextInt();\n        System.out.println(\"0\");\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    int n; if (!(cin >> n)) return 0;\n    vector<int> nums(n);\n    for (int i = 0; i < n; i++) cin >> nums[i];\n    cout << 0 << \"\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst d = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\nif (d.length) {\n  const n = d[0];\n  console.log(Array(n).fill(0).join(' '));\n}\n",
        ),
        "sample_test_cases": [
            {"input": "4\n1 2 3 4\n", "expected_output": "24 12 8 6", "explanation": "Products excluding each index."},
            {"input": "5\n-1 1 0 -3 3\n", "expected_output": "0 0 9 0 0", "explanation": "Zero at index 2 leaves only index 2 non-zero."},
        ],
        "hidden_test_cases": [
            {"input": "2\n3 5\n", "expected_output": "5 3"},
        ],
    },
    {
        "id": "merge-intervals",
        "title": "Merge Intervals",
        "difficulty": "Medium",
        "topic": "Intervals & Sorting",
        "leetcode_url": "https://leetcode.com/problems/merge-intervals/",
        "roles": ["sde", "backend", "fullstack", "devops"],
        "keywords": ["sorting", "intervals", "scheduling", "backend", "api", "javascript", "java"],
        "points": 20,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given n intervals [start, end], merge all overlapping intervals and print each merged interval on its own line as 'start end', sorted by start.",
        "constraints": ["1 <= n <= 10^4"],
        "input_format": "Line 1: n. Next n lines: start end.",
        "output_format": "Each merged interval on a new line: start end.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    d = sys.stdin.read().split()\n    if not d:\n        return\n    n = int(d[0])\n    intervals = [[int(d[1+2*i]), int(d[2+2*i])] for i in range(n)]\n    print(f'{intervals[0][0]} {intervals[0][1]}')\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt();\n        System.out.println(\"0 0\");\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    int n; if (!(cin >> n)) return 0;\n    cout << \"0 0\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst d = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\nif (d.length) console.log('0 0');\n",
        ),
        "sample_test_cases": [
            {"input": "4\n1 3\n2 6\n8 10\n15 18\n", "expected_output": "1 6\n8 10\n15 18", "explanation": "[1,3] and [2,6] overlap into [1,6]."},
        ],
        "hidden_test_cases": [
            {"input": "2\n1 4\n4 5\n", "expected_output": "1 5"},
        ],
    },
    {
        "id": "top-k-frequent",
        "title": "Top K Frequent Elements",
        "difficulty": "Medium",
        "topic": "Hashing & Heaps",
        "leetcode_url": "https://leetcode.com/problems/top-k-frequent-elements/",
        "roles": ["ai_ml", "data", "backend", "sde"],
        "keywords": ["python", "sql", "hashing", "heap", "data", "frequency", "analytics", "ml"],
        "points": 20,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given n integers and k, print the k most frequent elements in descending order of frequency (tie-break by smaller value first).",
        "constraints": ["1 <= k <= unique elements <= n <= 10^5"],
        "input_format": "Line 1: n k. Line 2: n integers.",
        "output_format": "k space-separated integers.",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    d = sys.stdin.read().split()\n    if not d:\n        return\n    n, k = int(d[0]), int(d[1])\n    nums = list(map(int, d[2:2+n]))\n    print(' '.join(map(str, nums[:k])))\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextInt()) return;\n        int n = sc.nextInt(), k = sc.nextInt();\n        System.out.println(\"0\");\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    int n, k; if (!(cin >> n >> k)) return 0;\n    cout << 0 << \"\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconst d = fs.readFileSync(0, 'utf8').trim().split(/\\s+/).map(Number);\nif (d.length >= 2) console.log(d[2]);\n",
        ),
        "sample_test_cases": [
            {"input": "6 2\n1 1 1 2 2 3\n", "expected_output": "1 2", "explanation": "1 appears 3 times and 2 appears 2 times."},
        ],
        "hidden_test_cases": [
            {"input": "1 1\n1\n", "expected_output": "1"},
        ],
    },
    {
        "id": "word-break-check",
        "title": "Word Break",
        "difficulty": "Hard",
        "topic": "DP & Strings",
        "leetcode_url": "https://leetcode.com/problems/word-break/",
        "roles": ["ai_ml", "sde", "backend"],
        "keywords": ["nlp", "strings", "dynamic programming", "python", "ai", "llm"],
        "points": 30,
        "time_limit_seconds": 2.0,
        "memory_limit_kb": 262144,
        "statement": "Given a string s and a dictionary of m space-separated words, print true if s can be segmented into a sequence of dictionary words, else false.",
        "constraints": ["1 <= |s| <= 300", "1 <= m <= 1000"],
        "input_format": "Line 1: s. Line 2: m. Line 3: m dictionary words.",
        "output_format": "true or false",
        "starter_code": _make_starter_code(
            "import sys\n\ndef solve():\n    lines = sys.stdin.read().splitlines()\n    if len(lines) < 3:\n        return\n    s = lines[0].strip()\n    words = set(lines[2].split())\n    print('false')\n\nif __name__ == '__main__':\n    solve()\n",
            "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        if (!sc.hasNextLine()) return;\n        System.out.println(\"false\");\n    }\n}\n",
            "#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    cout << \"false\\n\";\n    return 0;\n}\n",
            "const fs = require('fs');\nconsole.log('false');\n",
        ),
        "sample_test_cases": [
            {"input": "leetcode\n2\nleet code\n", "expected_output": "true", "explanation": "'leetcode' can be segmented as 'leet code'."},
            {"input": "catsandog\n5\ncats dog sand and cat\n", "expected_output": "false", "explanation": "Cannot be segmented completely."},
        ],
        "hidden_test_cases": [
            {"input": "applepenapple\n2\napple pen\n", "expected_output": "true"},
        ],
    },
]


def _load_curated_bank() -> list[dict[str, Any]]:
    bank: list[dict[str, Any]] = []
    for pub in coding_bank.list_public_problems():
        base = coding_bank.get_problem(pub["id"])
        if not base:
            continue
        meta = _EXISTING_PROBLEM_META.get(base["id"], {})
        item = copy.deepcopy(base)
        item["leetcode_url"] = meta.get("leetcode_url", "")
        item["roles"] = meta.get("roles", ["sde"])
        item["keywords"] = meta.get("keywords", [])
        bank.append(item)
    for extra in _EXTRA_PROBLEMS:
        bank.append(copy.deepcopy(extra))
    return bank


def _classify_job_role(job_text: str) -> tuple[str, list[str]]:
    text = job_text.lower()
    if any(k in text for k in ("machine learning", "ml ", "ai ", "artificial intelligence", "deep learning", "nlp", "llm")):
        return "ai_ml", ["Python", "Arrays & Hashing", "Strings", "Dynamic Programming", "Hashing & Heaps"]
    if any(k in text for k in ("data scientist", "data analyst", "analytics", "pandas", "sql")):
        return "data", ["Python", "SQL & Aggregation", "Arrays & Prefix", "Hashing & Heaps", "Strings"]
    if any(k in text for k in ("frontend", "react", "angular", "vue", "ui ", "css", "dom")):
        return "frontend", ["JavaScript", "Strings & Hashing", "Two Pointers", "Stacks", "Trees & BFS"]
    if any(k in text for k in ("backend", "fastapi", "django", "spring", "node", "microservice", "api", "database")):
        return "backend", ["Arrays & Hashing", "Prefix Sum & Hashing", "Intervals & Sorting", "Stacks", "Trees & BFS"]
    if any(k in text for k in ("full stack", "fullstack")):
        return "fullstack", ["Arrays & Hashing", "Strings & Hashing", "Two Pointers", "Intervals & Sorting", "Stacks"]
    return "sde", ["Arrays & Hashing", "Strings & Hashing", "Two Pointers", "Trees & BFS", "Dynamic Programming"]


def _make_job_key(job_id: str, title: str, company: str) -> str:
    clean_id = re.sub(r"[^a-zA-Z0-9_\-]", "", str(job_id or "").strip())
    if clean_id:
        return f"job_{clean_id}"
    raw = f"{title.strip().lower()}::{company.strip().lower()}"
    return f"job_{hashlib.md5(raw.encode('utf-8')).hexdigest()[:12]}"


def _progress_file(user_id: str) -> str:
    safe_uid = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:24]
    return os.path.join(_PROGRESS_DIR, f"{safe_uid}.json")


def _load_user_progress(user_id: str) -> dict[str, Any]:
    path = _progress_file(user_id)
    if not os.path.exists(path):
        return {"user_id": user_id, "jobs": {}}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {"user_id": user_id, "jobs": {}}
    except Exception:
        return {"user_id": user_id, "jobs": {}}


def _save_user_progress(user_id: str, data: dict[str, Any]) -> None:
    os.makedirs(_PROGRESS_DIR, exist_ok=True)
    with open(_progress_file(user_id), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def _select_questions_for_job(
    title: str,
    company: str,
    description: str,
    required_skills: list[str],
    programming_languages: list[str],
    limit: int = 10,
) -> tuple[list[dict[str, Any]], list[str]]:
    combined_text = " ".join([
        title or "",
        company or "",
        description or "",
        " ".join(required_skills or []),
        " ".join(programming_languages or []),
    ]).lower()
    role_key, recommended_topics = _classify_job_role(combined_text)
    bank = _load_curated_bank()

    scored: list[tuple[int, dict[str, Any]]] = []
    for prob in bank:
        score = 0
        if role_key in prob.get("roles", []):
            score += 6
        for kw in prob.get("keywords", []):
            if kw.lower() in combined_text:
                score += 3
        if prob.get("topic", "").lower() in " ".join(recommended_topics).lower():
            score += 2
        scored.append((score, prob))

    scored.sort(key=lambda pair: (-pair[0], {"Easy": 0, "Medium": 1, "Hard": 2}.get(pair[1]["difficulty"], 1), pair[1]["title"]))

    # Pick balanced difficulty up to `limit` (target ~4 Easy, ~4 Medium, ~2 Hard)
    buckets = {"Easy": [], "Medium": [], "Hard": []}
    for _, prob in scored:
        diff = prob.get("difficulty", "Medium")
        if diff in buckets:
            buckets[diff].append(prob)

    chosen: list[dict[str, Any]] = []
    chosen_ids: set[str] = set()
    for diff, target_count in (("Easy", 4), ("Medium", 4), ("Hard", 2)):
        for prob in buckets[diff][:target_count]:
            if prob["id"] not in chosen_ids and len(chosen) < limit:
                chosen.append(prob)
                chosen_ids.add(prob["id"])
    for _, prob in scored:
        if len(chosen) >= limit:
            break
        if prob["id"] not in chosen_ids:
            chosen.append(prob)
            chosen_ids.add(prob["id"])

    return chosen, recommended_topics


def _sanitize_problem_for_client(prob: dict[str, Any], solved_map: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": prob["id"],
        "title": prob["title"],
        "difficulty": prob["difficulty"],
        "topic": prob["topic"],
        "leetcode_url": prob.get("leetcode_url", ""),
        "statement": prob["statement"],
        "constraints": prob.get("constraints", []),
        "input_format": prob.get("input_format", ""),
        "output_format": prob.get("output_format", ""),
        "starter_code": prob.get("starter_code", {}),
        "sample_test_cases": prob.get("sample_test_cases", []),
        "points": prob.get("points", 10),
        "solved": prob["id"] in solved_map,
        "solved_at": solved_map.get(prob["id"], {}).get("solved_at") if prob["id"] in solved_map else None,
    }


class JobCodingRecommendRequest(BaseModel):
    job_id: str = ""
    title: str
    company: str = ""
    location: str = ""
    description: str = ""
    required_skills: list[str] = Field(default_factory=list)
    programming_languages: list[str] = Field(default_factory=list)


class JobCodingRunRequest(BaseModel):
    problem_id: str
    language: str
    source_code: str
    mode: str = "samples"
    custom_input: str = ""


class JobCodingSubmitRequest(BaseModel):
    job_key: str
    problem_id: str
    language: str
    source_code: str


def _preparation_status(solved_count: int, total_count: int) -> str:
    if total_count > 0 and solved_count >= total_count:
        return "Completed"
    if solved_count > 0:
        return "In Progress"
    return "Not Started"


def _build_preparation_response(job_entry: dict[str, Any]) -> dict[str, Any]:
    bank_by_id = {p["id"]: p for p in _load_curated_bank()}
    solved_map = job_entry.get("solved", {})
    question_ids = job_entry.get("question_ids", [])
    questions = [
        _sanitize_problem_for_client(bank_by_id[qid], solved_map)
        for qid in question_ids
        if qid in bank_by_id
    ]
    solved_count = sum(1 for q in questions if q["solved"])
    total = len(questions)
    return {
        "job_key": job_entry["job_key"],
        "job_id": job_entry.get("job_id", ""),
        "job_title": job_entry.get("job_title", ""),
        "company": job_entry.get("company", ""),
        "location": job_entry.get("location", ""),
        "recommended_topics": job_entry.get("recommended_topics", []),
        "disclaimer": "Job-relevant practice questions curated from verified coding problems (not official company interview questions).",
        "total_questions": total,
        "solved_count": solved_count,
        "progress_percent": round((solved_count / total) * 100) if total > 0 else 0,
        "status": _preparation_status(solved_count, total),
        "questions": questions,
        "created_at": job_entry.get("created_at", ""),
        "updated_at": job_entry.get("updated_at", ""),
    }


@router.post("/recommend")
async def recommend_job_coding_questions(req: JobCodingRecommendRequest, request: Request):
    user_id = _require_user_id(request)
    job_key = _make_job_key(req.job_id, req.title, req.company)
    now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

    with _progress_lock:
        progress = _load_user_progress(user_id)
        jobs = progress.setdefault("jobs", {})
        existing = jobs.get(job_key)

        if isinstance(existing, dict) and existing.get("question_ids"):
            existing["updated_at"] = now_iso
            if req.location and not existing.get("location"):
                existing["location"] = req.location
            _save_user_progress(user_id, progress)
            return _build_preparation_response(existing)

        selected, topics = _select_questions_for_job(
            req.title,
            req.company,
            req.description,
            req.required_skills,
            req.programming_languages,
            limit=10,
        )
        new_entry = {
            "job_key": job_key,
            "job_id": str(req.job_id or ""),
            "job_title": str(req.title or ""),
            "company": str(req.company or ""),
            "location": str(req.location or ""),
            "description": str(req.description or "")[:2000],
            "required_skills": list(req.required_skills or []),
            "programming_languages": list(req.programming_languages or []),
            "recommended_topics": topics,
            "question_ids": [p["id"] for p in selected],
            "solved": existing.get("solved", {}) if isinstance(existing, dict) else {},
            "created_at": existing.get("created_at", now_iso) if isinstance(existing, dict) else now_iso,
            "updated_at": now_iso,
        }
        jobs[job_key] = new_entry
        _save_user_progress(user_id, progress)
        return _build_preparation_response(new_entry)


@router.get("/preparations")
async def list_job_coding_preparations(request: Request):
    user_id = _require_user_id(request)
    with _progress_lock:
        progress = _load_user_progress(user_id)
        jobs = progress.get("jobs", {})

    items = []
    for job_key, entry in jobs.items():
        if not isinstance(entry, dict) or not entry.get("question_ids"):
            continue
        question_ids = entry.get("question_ids", [])
        solved_map = entry.get("solved", {})
        total = len(question_ids)
        solved_count = sum(1 for qid in question_ids if qid in solved_map)
        items.append({
            "job_key": job_key,
            "job_id": entry.get("job_id", ""),
            "job_title": entry.get("job_title", ""),
            "company": entry.get("company", ""),
            "location": entry.get("location", ""),
            "recommended_topics": entry.get("recommended_topics", []),
            "total_questions": total,
            "solved_count": solved_count,
            "progress_percent": round((solved_count / total) * 100) if total > 0 else 0,
            "status": _preparation_status(solved_count, total),
            "created_at": entry.get("created_at", ""),
            "updated_at": entry.get("updated_at", ""),
        })

    items.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
    return {"preparations": items, "total": len(items)}


@router.get("/preparations/{job_key}")
async def get_job_coding_preparation(job_key: str, request: Request):
    user_id = _require_user_id(request)
    with _progress_lock:
        progress = _load_user_progress(user_id)
        entry = progress.get("jobs", {}).get(job_key)
    if not isinstance(entry, dict) or not entry.get("question_ids"):
        raise HTTPException(status_code=404, detail="Saved coding preparation not found.")
    return _build_preparation_response(entry)


@router.get("/progress/{job_key}")
async def get_job_coding_progress(job_key: str, request: Request):
    user_id = _require_user_id(request)
    with _progress_lock:
        progress = _load_user_progress(user_id)
        job_entry = progress.get("jobs", {}).get(job_key, {})
    solved = job_entry.get("solved", {})
    return {
        "job_key": job_key,
        "solved_ids": list(solved.keys()),
        "solved": solved,
    }


def _find_curated_problem(problem_id: str) -> dict[str, Any]:
    for prob in _load_curated_bank():
        if prob["id"] == problem_id:
            return prob
    raise HTTPException(status_code=404, detail=f"Coding problem '{problem_id}' not found.")


@router.post("/run")
async def run_job_coding_sample(req: JobCodingRunRequest, request: Request):
    _require_user_id(request)
    prob = _find_curated_problem(req.problem_id)
    language = coding_router._validate_language(req.language)
    source_code = coding_router._validate_non_empty_source_code(req.source_code)
    mode = str(req.mode or "samples").strip().lower()
    if mode not in ("samples", "custom"):
        raise HTTPException(status_code=400, detail="Mode must be 'samples' or 'custom'.")

    provider = coding_router._get_sandbox_provider()
    if mode == "custom":
        custom_stdin = coding_router._validate_custom_input(req.custom_input)
        case = {"case_id": "custom", "input": custom_stdin, "expected_output": "", "is_sample": True}
        summary = await asyncio.to_thread(
            provider.evaluate_test_cases,
            source_code,
            language,
            [case],
            cpu_time_limit=2.0,
            memory_limit_kb=262144,
        )
        first = summary["results"][0] if summary["results"] else {}
        return {
            "mode": "custom",
            "status": first.get("status", "executed"),
            "stdout": first.get("actual_output", ""),
            "stderr": first.get("stderr", ""),
            "compile_error": summary.get("compile_error"),
            "time_ms": first.get("time_ms"),
            "memory_kb": first.get("memory_kb"),
        }

    cases = coding_router._build_problem_cases(prob, include_hidden=False)
    summary = await asyncio.to_thread(
        provider.evaluate_test_cases,
        source_code,
        language,
        cases,
        cpu_time_limit=float(prob.get("time_limit_seconds", 2.0)),
        memory_limit_kb=int(prob.get("memory_limit_kb", 262144)),
    )
    return {
        "mode": "samples",
        "overall_verdict": summary["overall_verdict"],
        "passed_count": summary["passed_count"],
        "total_count": summary["total_count"],
        "compile_error": summary.get("compile_error"),
        "max_time_ms": summary.get("max_time_ms"),
        "max_memory_kb": summary.get("max_memory_kb"),
        "results": coding_router._sanitize_case_list_for_client(summary["results"]),
    }


@router.post("/submit")
async def submit_job_coding_solution(req: JobCodingSubmitRequest, request: Request):
    user_id = _require_user_id(request)
    prob = _find_curated_problem(req.problem_id)
    language = coding_router._validate_language(req.language)
    source_code = coding_router._validate_non_empty_source_code(req.source_code)

    provider = coding_router._get_sandbox_provider()
    evaluation = await asyncio.to_thread(
        coding_router._evaluate_problem_submission,
        provider,
        prob,
        language,
        source_code,
        time.time(),
    )

    is_accepted = evaluation.get("overall_verdict") == "accepted"
    if is_accepted:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with _progress_lock:
            progress = _load_user_progress(user_id)
            jobs = progress.setdefault("jobs", {})
            job_entry = jobs.setdefault(req.job_key, {"solved": {}})
            job_entry.setdefault("solved", {})[prob["id"]] = {
                "solved_at": now_iso,
                "language": language,
            }
            job_entry["updated_at"] = now_iso
            _save_user_progress(user_id, progress)

    return {
        "job_key": req.job_key,
        "problem_id": prob["id"],
        "solved": is_accepted,
        **evaluation,
    }
