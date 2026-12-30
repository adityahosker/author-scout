# Author Discovery Experiments

## Objective

Evaluate whether Wikidata provides sufficient structured
information to discover fiction authors across France,
Germany and Mexico.

## Initial discovery strategy

Candidates were required to have:

- Human entity classification
- Novelist occupation
- Target-country citizenship
- Target writing language
- No recorded death date

The initial query returned 191 market-candidate records.

## Experimental results

| Market | Novelists | Writing language recorded | Target writing language | Target general language | Writers or novelists |
|---|---:|---:|---:|---:|---:|
| France | 1412 | 160 | 155 | 1224 | 10440 |
| Germany | 175 | 35 | 32 | 160 | 10229 |
| Mexico | 84 | 5 | 4 | 67 | 1360 |

## Findings

- 88.03% of the novelist market-candidate records lacked
  a dedicated writing-language statement.
- Target general-language coverage was 86.83%.
- Target writing-language coverage was 11.43%.
- Broadening occupation criteria produced 22,029
  market-candidate records.
- The combined occupation query timed out.
  Splitting it into country-specific queries succeeded.

## Design decision

Retain novelist occupation for the MVP.

Use writing-language and general-language properties
as separate discovery signals.

Prioritise candidates with direct writing-language
evidence. Require additional verification for candidates
identified through general-language information alone.

## Limitations

- Missing metadata can exclude relevant authors.
- Citizenship does not establish current residence.
- General language knowledge does not establish writing language.
- Missing death dates do not establish living status.
- Market-level totals may contain cross-market duplicates.
- Discovery candidates have not yet been qualified.
- Query results represent a snapshot of Wikidata and may change.