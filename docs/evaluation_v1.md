# Author Scout evaluation v1

## Question and sample

Which ranking surfaces more independently verified research leads in its first ten?
Use the original 30 held-out authors, ten per market. Keep missing names and sparse
records. Development included AI assistance and is excluded from final metrics.
One reviewer works manually, blind to rankings. Record any previous exposure to
scores or AI advice for these authors as a protocol deviation before proceeding.
No AI suggestions, summaries or generated decisions. Inspect the actual documents.
Original sources in another language can be read with a translation aid for comprehension.
Do not use a translation to infer the original language of the book.

## Review rubric

Check the same five criteria for everyone. Yes needs affirmative evidence.
No requires a documented contradiction of the criterion for the author.
A namesake, one translation, one work in another language or missing metadata
cannot by themselves disqualify a person. Mark unresolved conflicts Unknown.
Use these criteria even for a well-known author.

1. Identity. Match the person to the profile using a work, publisher or authority ID
   beyond the name. Resolve pseudonyms and namesakes before assigning evidence.
2. Published fiction. Identify a published novel or other original narrative fiction,
   including a short story collection. Exclude translation or editing credits alone.
3. Original target language. Verify one such work originally written in French,
   German or Spanish for the assigned market. Look for an original-language field,
   an explicit publisher statement or an author interview. Edition language, residence,
   an untranslated-looking title and spoken language alone are insufficient.
   Spanish plus a Mexico connection is a market proxy. It does not establish dialect.
4. Established track record. Identify two distinct published fiction works or one
   with independent professional recognition such as a juried literary award or
   a review of that work by an established editorial outlet. Editions count once.
   A debut by itself leaves this criterion unresolved.
5. Market connection. Document an explicit professional or biographical connection
   to the assigned country such as a national literary institution's profile stating
   the connection, a local publishing career or documented national affiliation.
   Distribution alone is insufficient. Record only the professional conclusion.

Consult publisher or national library records first, then an independent catalogue,
interview or award body as needed. Include the actual supporting links, numbered
in the order cited in the note. Wikidata is a starting point. For a decisive verdict
use at least one supporting page outside Wikidata. Search results are not citations.
For disputed evidence explain the ambiguity. Never collect contact details.
Use a consistent search sequence. No stopwatch deadline. Pause for breaks and log
actual active review time, including unsuccessful searches and corrections.
After checking the primary and alternative sources move on if key facts are unresolved.

All Yes gives Q. Any documented No gives N. Otherwise use U. Record the evidence
for each Yes, the contradiction for N and the missing criterion for U. Review before
sealing. After sealing preserve any discovered errors separately. Never edit labels
in response to predictions.

## Locked comparisons

Use the frozen Step 5 snapshot plus one cached Step 6C.1 enrichment pass over test
IDs. Preserve timestamped evidence before scoring. No manual notes, decisions,
review URLs, names or IDs enter the model. Adapt split loading only. Preserve the
Step 6D features, prompt, model digest, score safeguards and sampling options.
Share predictions for identical requests and keep author-specific citations.
Preserve invalid outputs. Resume transport failures only. No tuning on this split.

Primary comparison is validated AI against the enriched rule. The original
language-plus-title rule is a secondary reference. Rank descending within each
method using the original review-v1 digest tie order. No baseline substitutions
in the AI ranking. Report valid coverage by market and rejection reasons.
If fewer than ten valid predictions exist, report AI precision@10 as unavailable
and separately report verified leads per ten slots with empty slots unfilled.

Primary precision@10 is Q divided by 10. N and U earn no verified hit.
Show Q/N/U counts separately and a sensitivity range from Q/10 to (Q+U)/10.
Report cutoff tie sizes and the minimum and maximum hits across possible tied
selections. Show a descriptive 95% Wilson interval for the ten binary hits.
This small stratified set, overlapping lists, ties, shared predictions and a
single reviewer limit inference. The interval is illustrative, not a guarantee
for future leads. Do not claim statistical superiority, replies or conversions.

Record active manual review seconds across all 30 divided by Q count if nonzero.
Report model wall time, enrichment and human review separately. A ranking alone
does not qualify a lead. Do not claim time saved without comparable workflows.
