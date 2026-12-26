# Redaction benchmarks and design history

[The redactor](../src/amicus/sdk/core/redaction.py) documents the current bounds and coverage.
It keeps the reasons its patterns are shaped as they are; this note keeps the measurements and the superseded designs behind them.
Each timing was taken on the machine that ran that comparison, so figures are comparable within a table and not across sections.

## Labelled values (#434, #436)

The original guard protected bracketed labels at any distance and left non-bracket labels unprotected.
Extending that unbounded search to every separator made repeated anchors quadratic.

| Input | Characters | Unbounded non-bracket search |
| --- | ---: | ---: |
| `"key="*20000` | 80000 | 3.5 s |
| `"key="*40000` | 160000 | 14.2 s |

Doubling the input roughly quadrupled the time.
On the 20000-repeat input the cost grew roughly linearly with the peek limit.

| Peek limit | Time |
| ---: | ---: |
| 256 | 0.034 s |
| 1024 | 0.103 s |
| 4096 | 0.366 s |

The 1024 limit left about 20× headroom under the 2.0 s test budget and covered more than 12 times the widest fixture gap of under 80 characters.
The 4096 limit left only about 5.5× headroom, judged too little for slower CI runners for the same reason the JWT timing test limits its repetition count.
The bracketed branch retained its unlimited reach because a quote or bracket stops each search before the next bracketed anchor.
With both branches active, doubling the number of repetitions of `'x["key"]= '` roughly doubled the time.

| Repetitions | Characters | Time |
| ---: | ---: | ---: |
| 5000 | 50000 | 0.007 s |
| 10000 | 100000 | 0.014 s |
| 20000 | 200000 | 0.029 s |
| 40000 | 400000 | 0.057 s |

## JWT first segment (#439)

The original `{8,}` run after `eyJ` scanned to the end and backtracked at every anchor when no dot followed.
Doubling the input roughly quadrupled the time before the cap and doubled it afterwards.

| Input | Approximate characters | Unbounded | 512 after `eyJ` |
| --- | ---: | ---: | ---: |
| `"eyJ"*26666` | 80000 | 1432 ms | 18 ms |
| `"eyJ"*53332` | 160000 | 5676 ms | 37 ms |

Python 3.11+ offers possessive quantifiers (`{8,}+`) and atomic groups (`(?>...)`), but both suppress backtracking only within a single attempt.
Each new anchor still starts a fresh scan.
The left-context lookbehind `(?<![A-Za-z0-9_-])` stopped the quadratic behavior but missed embedded `xxxeyJ…` tokens.
The [differential sweep](../tests/sdk/test_redaction.py) uses that rejected alternative as a sensitivity control.

## Connection strings (#438, #440, #442)

The original scheme prefix `[a-zA-Z][\w+.-]*://` took about 15 s on 100 KB of unbroken text.
At every possible start the greedy run consumed the word and backtracked looking for the delimiter.
A possessive quantifier still rescanned the word, and a length limit would have required an arbitrary cutoff.
Group 1 returned the scheme verbatim, so starting at `://` preserved output on previous matches and also covered missing or non-letter-led schemes.
This closed a leak when a labelled replacement had consumed the scheme in `key=<...>://user:pw@host`.

The differential sweep originally selected a matcher by position until appending a pattern made it select the wrong one.
The default rule against narrowing coverage led #440 to retain #438's acceptance of `?` and `#` in passwords with a named user.
The empty-username branch excluded both because `custom://:8080?email=a@b` otherwise became `custom://:[redacted: secret value]@b`.
The named branch still masked the port and query of `https://host.example:8443?email=user@example.com`.
Before #443 a labelled marker in `https://host.example:8443?token=<secret>@x.example` could incidentally stop that match.
Running userinfo first removed that protection, as did collecting candidates from the original text in #445.
Issue #442 accepted losing RFC-invalid `x://u:ab?cd@h` to avoid those false positives.
Both password runs then shared one class, so the `(?(cs_user)...)` conditional and named username group became unnecessary.
A second review found that the username could still consume `host.example?foo` in `https://host.example?foo:bar12345678@x.example` and treat the following colon as a password separator.
All three runs now derive from the same terminators.

## Sequential substitutions (#443, #445)

Each pattern originally ran one `re.sub` pass on the preceding pass's output.
A substring match inside a password inserted a marker containing a space and a colon.
Both userinfo runs stopped at whitespace, leaving the tail exposed.

```text
redis://u:token=s3cr3tvalue0123456789%2Ftailsegment@host
-> redis://u:token=[redacted: secret value]%2Ftailsegment@host
```

Issue #443 put complete userinfo matches first.
Later candidates inside the replacement were already covered, and each subsequent pass rescanned candidates outside it.
No other matcher's replaced run could straddle the opening colon or closing at sign.
Two reviews caught overbroad versions of this claim because passwords can contain colons and PEM spans can contain spaces.
Issue #445 exposed the same ordering problem when a vendor pattern consumed only the prefix of a longer labelled value.

```text
token=ghp_<20 chars>-tailsegment -> token=[redacted: secret value]-tailsegment
```

Merging overlapping replacement spans from the original text removed the dependency on matcher order.
